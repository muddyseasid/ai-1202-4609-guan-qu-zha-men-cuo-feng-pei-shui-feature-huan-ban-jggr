"""M8 流量计报警隔离生命周期、读数接入闸门与中断降级快照服务。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from hydrogate.meter_quarantine.contracts import (
    HYD_METER_ISOLATED,
    HYD_METER_NORMAL,
    HYD_METER_RESET_PENDING,
    HYD_METER_STATES,
    HYD_READING_ACCEPTED,
    HYD_READING_QUARANTINED,
    HYD_READING_STALE_PRE_RESET,
    HydDegradedSnapshot,
    HydMeterState,
    HydOutageState,
    HydReadingIngestResult,
)

_HYD_OUTAGE_KEY = "hyd_query_outage"
_HYD_DEFAULT_MIN_SAMPLES = 1


class SluiceGateQueryOutageError(RuntimeError):
    """查询服务中断期间拒绝新查询（恢复前仅允许复用冻结快照）。"""

    def __init__(self, hyd_reason: str, hyd_started_at: str) -> None:
        super().__init__(f"HYD_QUERY_OUTAGE:{hyd_reason}")
        self.hyd_reason = hyd_reason
        self.hyd_started_at = hyd_started_at


class SluiceGateMeterQuarantineService:
    """管理流量计报警隔离、复位冷却、读数拒收与服务中断冻结。"""

    def __init__(self, hyd_conn: sqlite3.Connection) -> None:
        self._hyd_conn = hyd_conn

    # ------------------------------------------------------------------ 状态读取

    def list_hyd_meter_states(self) -> List[HydMeterState]:
        hyd_rows = self._hyd_conn.execute(
            "SELECT sluice_id, hyd_meter_state, hyd_alarm_at, hyd_reset_at, hyd_reason, "
            "hyd_post_reset_samples, hyd_min_samples, hyd_updated_at "
            "FROM hyd_meter_quarantine ORDER BY sluice_id ASC"
        ).fetchall()
        return [
            HydMeterState(
                sluice_id=r[0],
                hyd_state=r[1],
                hyd_alarm_at=r[2],
                hyd_reset_at=r[3],
                hyd_reason=r[4],
                hyd_post_reset_samples=int(r[5]),
                hyd_min_samples=int(r[6]),
                hyd_updated_at=r[7],
            )
            for r in hyd_rows
        ]

    def get_hyd_meter_state(self, sluice_id: str) -> Optional[HydMeterState]:
        hyd_row = self._hyd_conn.execute(
            "SELECT sluice_id, hyd_meter_state, hyd_alarm_at, hyd_reset_at, hyd_reason, "
            "hyd_post_reset_samples, hyd_min_samples, hyd_updated_at "
            "FROM hyd_meter_quarantine WHERE sluice_id = ?",
            (sluice_id,),
        ).fetchone()
        if hyd_row is None:
            return None
        return HydMeterState(
            sluice_id=hyd_row[0],
            hyd_state=hyd_row[1],
            hyd_alarm_at=hyd_row[2],
            hyd_reset_at=hyd_row[3],
            hyd_reason=hyd_row[4],
            hyd_post_reset_samples=int(hyd_row[5]),
            hyd_min_samples=int(hyd_row[6]),
            hyd_updated_at=hyd_row[7],
        )

    def is_hyd_quarantined(self, sluice_id: str) -> bool:
        """报警隔离（isolated）闸口一律剔出候选；复位冷却中的闸口不进入实测标准化。"""
        st = self.get_hyd_meter_state(sluice_id)
        return st is not None and st.hyd_state == HYD_METER_ISOLATED

    def hyd_quarantined_id_set(self) -> set[str]:
        return {m.sluice_id for m in self.list_hyd_meter_states() if m.hyd_state == HYD_METER_ISOLATED}

    def hyd_non_measured_id_set(self) -> set[str]:
        """所有不能贡献实测特征的闸口：隔离中 + 复位等待新采样中。"""
        out: set[str] = set()
        for m in self.list_hyd_meter_states():
            if m.hyd_state in (HYD_METER_ISOLATED, HYD_METER_RESET_PENDING):
                out.add(m.sluice_id)
            elif m.hyd_state == HYD_METER_NORMAL and m.hyd_post_reset_samples < max(1, m.hyd_min_samples):
                out.add(m.sluice_id)
        return out

    # ------------------------------------------------------------------ 报警 / 复位

    def raise_hyd_meter_alarm(
        self,
        sluice_id: str,
        hyd_at: str,
        hyd_reason: str = "HYD_FLOW_METER_ALARM",
        min_samples: int = _HYD_DEFAULT_MIN_SAMPLES,
    ) -> HydMeterState:
        """流量计报警：立即隔离。隔离期读数一律拒收，且不参与任何候选标准化。"""
        hyd_tid = str(sluice_id).strip()
        if not hyd_tid:
            raise ValueError("HYD_MISSING_METER_ID")
        hyd_min = max(1, int(min_samples))
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_meter_quarantine "
                "(sluice_id, hyd_meter_state, hyd_alarm_at, hyd_reset_at, hyd_reason, "
                "hyd_post_reset_samples, hyd_min_samples, hyd_updated_at) "
                "VALUES (?, ?, ?, '', ?, 0, ?, ?) "
                "ON CONFLICT(sluice_id) DO UPDATE SET hyd_meter_state=excluded.hyd_meter_state, "
                "hyd_alarm_at=excluded.hyd_alarm_at, hyd_reset_at='', hyd_reason=excluded.hyd_reason, "
                "hyd_post_reset_samples=0, hyd_min_samples=excluded.hyd_min_samples, hyd_updated_at=excluded.hyd_updated_at",
                (hyd_tid, HYD_METER_ISOLATED, hyd_at, hyd_reason, hyd_min, hyd_at),
            )
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = hyd_generation + 1, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_at, "restriction"),
            )
        state = self.get_hyd_meter_state(hyd_tid)
        assert state is not None
        return state

    def reset_hyd_meter(self, sluice_id: str, hyd_at: str) -> HydMeterState:
        """流量计复位：进入冷却等待。报警前迟到数据仍拒收，须等复位后新采样到账。"""
        hyd_tid = str(sluice_id).strip()
        state = self.get_hyd_meter_state(hyd_tid)
        if state is None:
            raise ValueError(f"HYD_METER_NOT_QUARANTINED:{hyd_tid}")
        with self._hyd_conn:
            self._hyd_conn.execute(
                "UPDATE hyd_meter_quarantine SET hyd_meter_state = ?, hyd_reset_at = ?, "
                "hyd_post_reset_samples = 0, hyd_updated_at = ? WHERE sluice_id = ?",
                (HYD_METER_RESET_PENDING, hyd_at, hyd_at, hyd_tid),
            )
        state = self.get_hyd_meter_state(hyd_tid)
        assert state is not None
        return state

    # ------------------------------------------------------------------ 读数接入闸门

    def gate_hyd_reading(
        self,
        sluice_id: str,
        hyd_sampled_at: str,
        hyd_arrived_at: str,
        hyd_at: str,
    ) -> HydReadingIngestResult:
        """读数接入前的隔离闸门，返回处置结论；只有 accepted 的读数才允许落库参与特征。"""
        state = self.get_hyd_meter_state(sluice_id)
        if state is None or state.hyd_state == HYD_METER_NORMAL:
            return HydReadingIngestResult(
                sluice_id=sluice_id,
                hyd_outcome=HYD_READING_ACCEPTED,
                hyd_meter_state=state.hyd_state if state else HYD_METER_NORMAL,
                hyd_sampled_at=hyd_sampled_at,
                hyd_persisted=True,
            )

        if state.hyd_state == HYD_METER_ISOLATED:
            # 规则：流量计一报警，隔离的读数不得参与任何候选的流量特征标准化。
            return HydReadingIngestResult(
                sluice_id=sluice_id,
                hyd_outcome=HYD_READING_QUARANTINED,
                hyd_meter_state=HYD_METER_ISOLATED,
                hyd_sampled_at=hyd_sampled_at,
                hyd_detail=f"reading rejected while meter isolated since {state.hyd_alarm_at}",
                hyd_persisted=False,
            )

        # reset_pending：仅接受严格晚于复位时刻采样的新数据；报警前采下的迟到数据拒收。
        if hyd_sampled_at <= state.hyd_reset_at:
            return HydReadingIngestResult(
                sluice_id=sluice_id,
                hyd_outcome=HYD_READING_STALE_PRE_RESET,
                hyd_meter_state=HYD_METER_RESET_PENDING,
                hyd_sampled_at=hyd_sampled_at,
                hyd_detail=(
                    f"pre-reset reading (sampled {hyd_sampled_at} <= reset {state.hyd_reset_at}) "
                    "cannot restore measured ranking; awaiting fresh samples"
                ),
                hyd_persisted=False,
            )

        return HydReadingIngestResult(
            sluice_id=sluice_id,
            hyd_outcome=HYD_READING_ACCEPTED,
            hyd_meter_state=HYD_METER_RESET_PENDING,
            hyd_sampled_at=hyd_sampled_at,
            hyd_persisted=True,
        )

    def register_hyd_accepted_sample(self, sluice_id: str, hyd_at: str) -> Optional[HydMeterState]:
        """登记一条已落库的复位后新采样；达到阈值即恢复 normal 实测资格。"""
        state = self.get_hyd_meter_state(sluice_id)
        if state is None:
            return None
        if state.hyd_state != HYD_METER_RESET_PENDING:
            return state
        hyd_n = state.hyd_post_reset_samples + 1
        hyd_new_state = HYD_METER_NORMAL if hyd_n >= max(1, state.hyd_min_samples) else HYD_METER_RESET_PENDING
        with self._hyd_conn:
            self._hyd_conn.execute(
                "UPDATE hyd_meter_quarantine SET hyd_post_reset_samples = ?, hyd_meter_state = ?, hyd_updated_at = ? "
                "WHERE sluice_id = ?",
                (hyd_n, hyd_new_state, hyd_at, sluice_id),
            )
        return self.get_hyd_meter_state(sluice_id)

    def clear_hyd_meter(self, sluice_id: str) -> None:
        """解除隔离记录（主要用于测试与人工核销）。"""
        with self._hyd_conn:
            self._hyd_conn.execute("DELETE FROM hyd_meter_quarantine WHERE sluice_id = ?", (sluice_id,))

    # ------------------------------------------------------------------ 服务中断 / 恢复

    def read_hyd_outage(self) -> HydOutageState:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_state_json FROM hyd_outage_state WHERE hyd_state_key = ?",
            (_HYD_OUTAGE_KEY,),
        ).fetchone()
        if hyd_row is None:
            return HydOutageState(hyd_outage_active=False)
        doc = json.loads(hyd_row[0])
        return HydOutageState(
            hyd_outage_active=bool(doc.get("active", False)),
            hyd_started_at=str(doc.get("started_at", "")),
            hyd_recovered_at=str(doc.get("recovered_at", "")),
            hyd_reason=str(doc.get("reason", "")),
        )

    def begin_hyd_outage(self, hyd_at: str, hyd_reason: str = "HYD_QUERY_SERVICE_OUTAGE") -> HydOutageState:
        doc = json.dumps(
            {"active": True, "started_at": hyd_at, "recovered_at": "", "reason": hyd_reason},
            ensure_ascii=False,
        )
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_outage_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(hyd_state_key) DO UPDATE SET hyd_state_json=excluded.hyd_state_json, hyd_updated_at=excluded.hyd_updated_at",
                (_HYD_OUTAGE_KEY, doc, hyd_at),
            )
        return self.read_hyd_outage()

    def recover_hyd_outage(self, hyd_at: str) -> HydOutageState:
        cur = self.read_hyd_outage()
        doc = json.dumps(
            {
                "active": False,
                "started_at": cur.hyd_started_at,
                "recovered_at": hyd_at,
                "reason": cur.hyd_reason,
            },
            ensure_ascii=False,
        )
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_outage_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(hyd_state_key) DO UPDATE SET hyd_state_json=excluded.hyd_state_json, hyd_updated_at=excluded.hyd_updated_at",
                (_HYD_OUTAGE_KEY, doc, hyd_at),
            )
        return self.read_hyd_outage()

    def ensure_hyd_query_available(self) -> None:
        """中断期间直接拒绝新查询；恢复后由快照机制沿用隔离期降级排序。"""
        outage = self.read_hyd_outage()
        if outage.hyd_outage_active:
            raise SluiceGateQueryOutageError(outage.hyd_reason, outage.hyd_started_at)

    # ------------------------------------------------------------------ 降级快照冻结

    def save_hyd_degraded_snapshot(
        self,
        canal_branch: str,
        hyd_at: str,
        hyd_ranking_mode: str,
        hyd_ranked_ids: Sequence[str],
        hyd_editions: Dict[str, int],
        hyd_isolated_ids: Sequence[str],
        hyd_reason: str,
    ) -> HydDegradedSnapshot:
        """冻结隔离/中断期间的降级排序，恢复查询后仍按该排序签发凭据。"""
        hyd_seed = "|".join(
            [
                canal_branch,
                hyd_at,
                hyd_ranking_mode,
                ",".join(hyd_ranked_ids),
                ",".join(sorted(hyd_isolated_ids)),
                json.dumps(hyd_editions, sort_keys=True),
            ]
        )
        snap_id = "DGS-" + hashlib.sha256(hyd_seed.encode("utf-8")).hexdigest()[:16].upper()
        snap = HydDegradedSnapshot(
            hyd_snapshot_id=snap_id,
            canal_branch=canal_branch,
            hyd_created_at=hyd_at,
            hyd_ranking_mode=hyd_ranking_mode,
            hyd_ranked_ids=tuple(hyd_ranked_ids),
            hyd_editions=dict(hyd_editions),
            hyd_isolated_ids=tuple(sorted(hyd_isolated_ids)),
            hyd_reason=hyd_reason,
        )
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT OR IGNORE INTO hyd_degraded_snapshots (hyd_snapshot_id, canal_branch, hyd_created_at, hyd_snapshot_json) "
                "VALUES (?, ?, ?, ?)",
                (snap_id, canal_branch, hyd_at, json.dumps(snap.serialize_hyd_snapshot(), ensure_ascii=False)),
            )
        return snap

    def load_hyd_degraded_snapshot(self, snap_id: str) -> Optional[HydDegradedSnapshot]:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_snapshot_json FROM hyd_degraded_snapshots WHERE hyd_snapshot_id = ?",
            (snap_id,),
        ).fetchone()
        if hyd_row is None:
            return None
        return self._hyd_deserialize_snapshot(json.loads(hyd_row[0]))

    def latest_hyd_degraded_snapshot(
        self,
        canal_branch: str,
        hyd_editions: Optional[Dict[str, int]] = None,
    ) -> Optional[HydDegradedSnapshot]:
        """读取支渠最近一次冻结快照；给定世代时要求世代一致，避免跨版本误用。"""
        hyd_rows = self._hyd_conn.execute(
            "SELECT hyd_snapshot_json FROM hyd_degraded_snapshots WHERE canal_branch = ? "
            "ORDER BY hyd_created_at DESC, hyd_snapshot_id DESC",
            (canal_branch,),
        ).fetchall()
        for (raw,) in hyd_rows:
            snap = self._hyd_deserialize_snapshot(json.loads(raw))
            if hyd_editions is not None and snap.hyd_editions != hyd_editions:
                continue
            return snap
        return None

    @staticmethod
    def _hyd_deserialize_snapshot(doc: Dict[str, Any]) -> HydDegradedSnapshot:
        return HydDegradedSnapshot(
            hyd_snapshot_id=str(doc["snapshot_id"]),
            canal_branch=str(doc["canal_branch"]),
            hyd_created_at=str(doc["created_at"]),
            hyd_ranking_mode=str(doc["ranking_mode"]),
            hyd_ranked_ids=tuple(str(x) for x in doc.get("ranked_ids", [])),
            hyd_editions={str(k): int(v) for k, v in doc.get("bound_editions", {}).items()},
            hyd_isolated_ids=tuple(str(x) for x in doc.get("isolated_ids", [])),
            hyd_reason=str(doc.get("reason", "")),
        )
