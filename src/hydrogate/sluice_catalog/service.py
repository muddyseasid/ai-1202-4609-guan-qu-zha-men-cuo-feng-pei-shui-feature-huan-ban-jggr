import json
import sqlite3
from typing import Any, Dict, List, Sequence

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem, SluiceGateEditionRecord, SluiceGateStageSummary
from hydrogate.sluice_catalog.gate_editions import (
    hyd_deserialize_catalog,
    hyd_serialize_catalog,
    hyd_validate_stage_rows,
)


class SluiceGateCatalogConflictError(RuntimeError):
    pass


class SluiceGateCatalogService:
    def __init__(self, hyd_conn: sqlite3.Connection) -> None:
        self._hyd_conn = hyd_conn

    def current_hyd_cat_gen(self) -> int:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_generation FROM hyd_edition_ledger WHERE hyd_domain_slot = ?",
            ("catalog",),
        ).fetchone()
        return int(hyd_row[0]) if hyd_row else 1

    def list_hyd_items(self) -> List[SluiceGateCatalogItem]:
        hyd_rows = self._hyd_conn.execute(
            "SELECT sluice_id, sluice_title, canal_branch, sluice_code, sluice_tags_json, flow_rate_m3h, "
            "hyd_base_score, sluice_exp_pos, sluice_is_new, hyd_win_start, hyd_win_end, sluice_meta_json "
            "FROM hyd_active_sluices ORDER BY sluice_id ASC"
        ).fetchall()
        return [
            SluiceGateCatalogItem(
                sluice_id=r[0],
                sluice_title=r[1],
                canal_branch=r[2],
                sluice_code=r[3],
                hyd_tags=tuple(json.loads(r[4])),
                flow_rate_m3h=float(r[5]),
                hyd_base_score=float(r[6]),
                sluice_exp_pos=int(r[7]),
                sluice_is_new=bool(r[8]),
                hyd_win_start=r[9],
                hyd_win_end=r[10],
                hyd_meta=json.loads(r[11]),
            )
            for r in hyd_rows
        ]

    def stage_hyd_batch(self, hyd_batch_id: str, hyd_rows: Sequence[Dict[str, Any]], hyd_at: str) -> SluiceGateStageSummary:
        hyd_bid = hyd_batch_id.strip()
        if not hyd_bid:
            raise ValueError("HYD_EMPTY_BATCH_ID")
        hyd_ok, hyd_bad = hyd_validate_stage_rows(hyd_rows)
        with self._hyd_conn:
            self._hyd_conn.execute("DELETE FROM hyd_staged_sluices WHERE hyd_batch_id = ?", (hyd_bid,))
            for gate_unit in hyd_ok:
                self._hyd_conn.execute(
                    "INSERT INTO hyd_staged_sluices (hyd_batch_id, sluice_id, hyd_snapshot_json, hyd_updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (hyd_bid, gate_unit.sluice_id, json.dumps(gate_unit.serialize_hyd_item(), ensure_ascii=False), hyd_at),
                )
        return SluiceGateStageSummary(hyd_batch_id=hyd_bid, hyd_accepted_n=len(hyd_ok), hyd_rejected_rows=tuple(hyd_bad))

    def _save_hyd_snapshot(self, hyd_gen: int, hyd_act: str, hyd_at: str) -> SluiceGateEditionRecord:
        hyd_cur = self.list_hyd_items()
        hyd_blob = hyd_serialize_catalog(hyd_cur)
        self._hyd_conn.execute(
            "INSERT OR REPLACE INTO hyd_catalog_snapshots (hyd_generation, hyd_source_action, hyd_updated_at, hyd_snapshot_json) "
            "VALUES (?, ?, ?, ?)",
            (hyd_gen, hyd_act, hyd_at, hyd_blob),
        )
        return SluiceGateEditionRecord(hyd_generation=hyd_gen, hyd_item_n=len(hyd_cur), hyd_source_action=hyd_act, hyd_pub_at=hyd_at)

    def _upsert_hyd_row(self, gate_unit: SluiceGateCatalogItem) -> None:
        self._hyd_conn.execute(
            "INSERT INTO hyd_active_sluices "
            "(sluice_id, sluice_title, canal_branch, sluice_code, sluice_tags_json, flow_rate_m3h, "
            "hyd_base_score, sluice_exp_pos, sluice_is_new, hyd_win_start, hyd_win_end, sluice_meta_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(sluice_id) DO UPDATE SET "
            "sluice_title=excluded.sluice_title, canal_branch=excluded.canal_branch, sluice_code=excluded.sluice_code, "
            "sluice_tags_json=excluded.sluice_tags_json, flow_rate_m3h=excluded.flow_rate_m3h, "
            "hyd_base_score=excluded.hyd_base_score, sluice_exp_pos=excluded.sluice_exp_pos, "
            "sluice_is_new=excluded.sluice_is_new, hyd_win_start=excluded.hyd_win_start, "
            "hyd_win_end=excluded.hyd_win_end, sluice_meta_json=excluded.sluice_meta_json",
            (
                gate_unit.sluice_id,
                gate_unit.sluice_title,
                gate_unit.canal_branch,
                gate_unit.sluice_code,
                json.dumps(list(gate_unit.hyd_tags), ensure_ascii=False),
                gate_unit.flow_rate_m3h,
                gate_unit.hyd_base_score,
                gate_unit.sluice_exp_pos,
                1 if gate_unit.sluice_is_new else 0,
                gate_unit.hyd_win_start,
                gate_unit.hyd_win_end,
                json.dumps(gate_unit.hyd_meta, ensure_ascii=False),
            ),
        )

    def publish_hyd_batch(self, hyd_batch_id: str, hyd_exp_gen: int, hyd_at: str) -> SluiceGateEditionRecord:
        hyd_live = self.current_hyd_cat_gen()
        if int(hyd_exp_gen) != hyd_live:
            raise SluiceGateCatalogConflictError(f"HYD_STALE_GENERATION: expected={hyd_exp_gen} live={hyd_live}")
        hyd_staged = self._hyd_conn.execute(
            "SELECT hyd_snapshot_json FROM hyd_staged_sluices WHERE hyd_batch_id = ? ORDER BY sluice_id ASC",
            (hyd_batch_id,),
        ).fetchall()
        if not hyd_staged:
            raise ValueError(f"HYD_EMPTY_STAGE_BATCH: {hyd_batch_id}")
        with self._hyd_conn:
            hyd_has = self._hyd_conn.execute("SELECT 1 FROM hyd_catalog_snapshots WHERE hyd_generation = ?", (hyd_live,)).fetchone()
            if hyd_has is None:
                self._save_hyd_snapshot(hyd_live, "baseline", hyd_at)
            for (hyd_pstr,) in hyd_staged:
                gate_unit = hyd_deserialize_catalog("[" + hyd_pstr + "]")[0]
                self._upsert_hyd_row(gate_unit)
            self._hyd_conn.execute("DELETE FROM hyd_staged_sluices WHERE hyd_batch_id = ?", (hyd_batch_id,))
            hyd_next = hyd_live + 1
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = ?, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_next, hyd_at, "catalog"),
            )
            return self._save_hyd_snapshot(hyd_next, f"publish:{hyd_batch_id}", hyd_at)

    def restore_hyd_generation(self, hyd_target_gen: int, hyd_exp_gen: int, hyd_at: str) -> SluiceGateEditionRecord:
        hyd_live = self.current_hyd_cat_gen()
        if int(hyd_exp_gen) != hyd_live:
            raise SluiceGateCatalogConflictError(f"HYD_STALE_GENERATION: expected={hyd_exp_gen} live={hyd_live}")
        hyd_snap = self._hyd_conn.execute(
            "SELECT hyd_snapshot_json FROM hyd_catalog_snapshots WHERE hyd_generation = ?",
            (int(hyd_target_gen),),
        ).fetchone()
        if hyd_snap is None:
            raise ValueError(f"HYD_UNKNOWN_SNAPSHOT: {hyd_target_gen}")
        gate_units = hyd_deserialize_catalog(hyd_snap[0])
        with self._hyd_conn:
            self._hyd_conn.execute("DELETE FROM hyd_active_sluices")
            for gate_unit in gate_units:
                self._upsert_hyd_row(gate_unit)
            hyd_next = hyd_live + 1
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = ?, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_next, hyd_at, "catalog"),
            )
            return self._save_hyd_snapshot(hyd_next, f"restore:{hyd_target_gen}", hyd_at)
