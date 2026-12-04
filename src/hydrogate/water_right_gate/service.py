import json
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.water_right_gate.contracts import (
    SluiceGateAccessGrant,
    SluiceGateRestrictionRule,
    SluiceGateVisibilitySnapshot,
)
from hydrogate.water_right_gate.allocation_guard import hyd_evaluate_visibility


class SluiceGateRestrictionService:
    def __init__(self, hyd_conn: sqlite3.Connection) -> None:
        self._hyd_conn = hyd_conn

    def current_hyd_rest_gen(self) -> int:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_generation FROM hyd_edition_ledger WHERE hyd_domain_slot = ?",
            ("restriction",),
        ).fetchone()
        return int(hyd_row[0]) if hyd_row else 1

    def list_hyd_restrictions(self) -> List[SluiceGateRestrictionRule]:
        hyd_rows = self._hyd_conn.execute(
            "SELECT sluice_id, hyd_block_reason, hyd_win_start, hyd_win_end, hyd_is_blocked "
            "FROM hyd_restriction_rules ORDER BY sluice_id ASC, hyd_win_start ASC"
        ).fetchall()
        return [
            SluiceGateRestrictionRule(
                sluice_id=r[0],
                hyd_block_reason=r[1],
                hyd_win_start=r[2],
                hyd_win_end=r[3],
                hyd_is_blocked=bool(r[4]),
            )
            for r in hyd_rows
        ]

    def set_hyd_restriction(self, hyd_payload: Dict[str, Any], hyd_at: str) -> Dict[str, Any]:
        hyd_tid = str(hyd_payload.get("sluice_id", hyd_payload.get("item_id", ""))).strip()
        hyd_rc = str(hyd_payload.get("reason", hyd_payload.get("reason_code", "HYD_MANUAL_HOLD"))).strip()
        hyd_ws = str(hyd_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        hyd_we = str(hyd_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        hyd_sp = bool(hyd_payload.get("suspended", True))
        if not hyd_tid or hyd_we <= hyd_ws:
            raise ValueError("HYD_INVALID_RESTRICTION")
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_restriction_rules (sluice_id, hyd_block_reason, hyd_win_start, hyd_win_end, hyd_is_blocked) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(sluice_id, hyd_win_start) DO UPDATE SET "
                "hyd_block_reason=excluded.hyd_block_reason, hyd_win_end=excluded.hyd_win_end, hyd_is_blocked=excluded.hyd_is_blocked",
                (hyd_tid, hyd_rc, hyd_ws, hyd_we, 1 if hyd_sp else 0),
            )
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = hyd_generation + 1, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_at, "restriction"),
            )
        return {"sluice_id": hyd_tid, "suspended": hyd_sp, "restriction_generation": self.current_hyd_rest_gen()}

    def upsert_hyd_grant(self, hyd_payload: Dict[str, Any], hyd_at: str) -> Dict[str, Any]:
        hyd_uid = str(hyd_payload.get("user_id", "")).strip()
        hyd_ten = str(hyd_payload.get("tenant", "")).strip()
        hyd_rol = str(hyd_payload.get("role", "")).strip()
        hyd_ws = str(hyd_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        hyd_we = str(hyd_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        hyd_rev = bool(hyd_payload.get("revoked", False))
        if not hyd_uid or hyd_we <= hyd_ws:
            raise ValueError("HYD_INVALID_GRANT")
        hyd_k = f"hyd_grant:{hyd_uid}"
        hyd_doc = json.dumps(
            {"user_id": hyd_uid, "tenant": hyd_ten, "role": hyd_rol, "win_start": hyd_ws, "win_end": hyd_we, "revoked": hyd_rev},
            ensure_ascii=False,
        )
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_runtime_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(hyd_state_key) DO UPDATE SET hyd_state_json=excluded.hyd_state_json, hyd_updated_at=excluded.hyd_updated_at",
                (hyd_k, hyd_doc, hyd_at),
            )
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = hyd_generation + 1, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_at, "restriction"),
            )
        return {"user_id": hyd_uid, "revoked": hyd_rev, "restriction_generation": self.current_hyd_rest_gen()}

    def get_hyd_grant(self, hyd_uid: Optional[str]) -> Optional[SluiceGateAccessGrant]:
        if not hyd_uid:
            return None
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_state_json FROM hyd_runtime_state WHERE hyd_state_key = ?",
            (f"hyd_grant:{hyd_uid}",),
        ).fetchone()
        if hyd_row is None:
            return None
        hyd_d = json.loads(hyd_row[0])
        return SluiceGateAccessGrant(
            hyd_user_id=str(hyd_d["user_id"]),
            hyd_tenant=str(hyd_d["tenant"]),
            hyd_role=str(hyd_d["role"]),
            hyd_win_start=str(hyd_d["win_start"]),
            hyd_win_end=str(hyd_d["win_end"]),
            hyd_revoked=bool(hyd_d["revoked"]),
        )

    def evaluate_hyd_items(
        self,
        gate_units: Sequence[SluiceGateCatalogItem],
        hyd_at: str,
        hyd_uid: Optional[str] = None,
    ) -> SluiceGateVisibilitySnapshot:
        hyd_gr = self.get_hyd_grant(hyd_uid)
        hyd_vids, hyd_blk, hyd_am, hyd_mr = hyd_evaluate_visibility(
            gate_units, self.list_hyd_restrictions(), hyd_at, hyd_grant=hyd_gr
        )
        return SluiceGateVisibilitySnapshot(
            hyd_rest_gen=self.current_hyd_rest_gen(),
            hyd_visible_ids=tuple(hyd_vids),
            hyd_blocked=tuple(hyd_blk),
            hyd_all_masked=hyd_am,
            hyd_mask_reason=hyd_mr,
        )
