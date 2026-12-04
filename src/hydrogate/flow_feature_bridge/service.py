import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.flow_feature_bridge.contracts import SluiceGateSignalBundle, SluiceGateTelemetryPoint
from hydrogate.flow_feature_bridge.unit_adapter import (
    hyd_compute_srm_guardrail,
    hyd_convert_to_canonical_unit,
    hyd_resolve_point_in_time_signals,
)
from hydrogate.meter_quarantine.service import SluiceGateMeterQuarantineService


class SluiceGateTelemetryService:
    def __init__(
        self,
        hyd_conn: sqlite3.Connection,
        hyd_quarantine: Optional[SluiceGateMeterQuarantineService] = None,
    ) -> None:
        self._hyd_conn = hyd_conn
        self._hyd_quarantine = hyd_quarantine or SluiceGateMeterQuarantineService(hyd_conn)

    def current_hyd_tel_gen(self) -> int:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_generation FROM hyd_edition_ledger WHERE hyd_domain_slot = ?",
            ("telemetry",),
        ).fetchone()
        return int(hyd_row[0]) if hyd_row else 1

    def active_hyd_schema(self) -> str:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_state_json FROM hyd_runtime_state WHERE hyd_state_key = ?",
            ("hyd_telemetry_schema",),
        ).fetchone()
        return str(hyd_row[0]) if hyd_row else "v2"

    def list_hyd_points(self) -> List[SluiceGateTelemetryPoint]:
        hyd_rows = self._hyd_conn.execute(
            "SELECT sluice_id, hyd_obs_val, hyd_obs_unit, hyd_schema_ver, hyd_sampled_at, hyd_arrived_at, hyd_exp_arm, hyd_arm_impr, hyd_arm_fail "
            "FROM hyd_telemetry_feed ORDER BY hyd_sampled_at ASC, hyd_arrived_at ASC"
        ).fetchall()
        return [
            SluiceGateTelemetryPoint(
                sluice_id=r[0],
                hyd_obs_val=float(r[1]),
                hyd_obs_unit=r[2],
                hyd_schema_ver=r[3],
                hyd_sampled_at=r[4],
                hyd_arrived_at=r[5],
                hyd_exp_arm=r[6],
                hyd_arm_impr=int(r[7]),
                hyd_arm_fail=int(r[8]),
            )
            for r in hyd_rows
        ]

    def ingest_hyd_point(self, hyd_payload: Dict[str, Any], hyd_at: str) -> Dict[str, Any]:
        hyd_tid = str(hyd_payload.get("sluice_id", hyd_payload.get("item_id", ""))).strip()
        hyd_u = str(hyd_payload.get("unit", "m3/h")).strip()
        hyd_sv = str(hyd_payload.get("schema_ver", "v2")).strip()
        hyd_sa = str(hyd_payload.get("sampled_at", hyd_at)).strip()
        hyd_ia = str(hyd_payload.get("ingested_at", hyd_at)).strip()
        hyd_rv = float(hyd_payload.get("value", hyd_payload.get("raw_value", 0.0)))
        hyd_cv, hyd_cu = hyd_convert_to_canonical_unit(hyd_rv, hyd_u)
        hyd_arm = str(hyd_payload.get("arm", "")).strip()
        hyd_exp = int(hyd_payload.get("exposures", 0))
        hyd_fl = int(hyd_payload.get("failures", 0))
        if not hyd_tid:
            raise ValueError("HYD_MISSING_TELEMETRY_ID")

        # M8 隔离闸门：报警隔离读数拒收；复位后仅放行严格晚于复位时刻的新采样，
        # 报警前采下的迟到数据拒收，不能恢复实测排序。
        hyd_gate = self._hyd_quarantine.gate_hyd_reading(hyd_tid, hyd_sa, hyd_ia, hyd_at)
        if not hyd_gate.hyd_persisted:
            return {
                "sluice_id": hyd_tid,
                "canonical_value": hyd_cv,
                "canonical_unit": hyd_cu,
                "schema_ver": hyd_sv,
                "telemetry_generation": self.current_hyd_tel_gen(),
                "quarantine": hyd_gate.serialize_hyd_ingest(),
                "persisted": False,
            }

        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_telemetry_feed "
                "(sluice_id, hyd_obs_val, hyd_obs_unit, hyd_schema_ver, hyd_sampled_at, hyd_arrived_at, hyd_exp_arm, hyd_arm_impr, hyd_arm_fail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (hyd_tid, hyd_rv, hyd_u, hyd_sv, hyd_sa, hyd_ia, hyd_arm, hyd_exp, hyd_fl),
            )
            self._hyd_conn.execute(
                "INSERT INTO hyd_runtime_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(hyd_state_key) DO UPDATE SET hyd_state_json=excluded.hyd_state_json, hyd_updated_at=excluded.hyd_updated_at",
                ("hyd_telemetry_schema", hyd_sv, hyd_at),
            )
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = hyd_generation + 1, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_at, "telemetry"),
            )
            hyd_meter = self._hyd_quarantine.register_hyd_accepted_sample(hyd_tid, hyd_at)
        return {
            "sluice_id": hyd_tid,
            "canonical_value": hyd_cv,
            "canonical_unit": hyd_cu,
            "schema_ver": hyd_sv,
            "telemetry_generation": self.current_hyd_tel_gen(),
            "persisted": True,
            "quarantine": hyd_gate.serialize_hyd_ingest(),
            "meter_state": hyd_meter.serialize_hyd_meter() if hyd_meter is not None else None,
        }

    def resolve_hyd_bundle(self, gate_units: Sequence[SluiceGateCatalogItem], hyd_at: str) -> SluiceGateSignalBundle:
        hyd_readings = self.list_hyd_points()
        # 防御性排除：隔离读数即便存在于流水表中，也绝不进入任何候选的特征标准化。
        hyd_quarantined = self._hyd_quarantine.hyd_quarantined_id_set()
        hyd_safe_readings = [r for r in hyd_readings if r.sluice_id not in hyd_quarantined]
        hyd_safe_units = [g for g in gate_units if g.sluice_id not in hyd_quarantined]
        hyd_res = hyd_resolve_point_in_time_signals(hyd_safe_units, hyd_safe_readings, hyd_at)
        hyd_grd = hyd_compute_srm_guardrail(hyd_safe_readings, hyd_at)
        return SluiceGateSignalBundle(
            hyd_tel_gen=self.current_hyd_tel_gen(),
            hyd_active_schema=self.active_hyd_schema(),
            hyd_signals=hyd_res,
            hyd_guardrail=hyd_grd,
            hyd_quarantined_ids=tuple(sorted(hyd_quarantined)),
            hyd_meter_states=tuple(m.serialize_hyd_meter() for m in self._hyd_quarantine.list_hyd_meter_states()),
        )
