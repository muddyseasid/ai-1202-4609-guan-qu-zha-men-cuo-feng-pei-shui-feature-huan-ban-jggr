import json
import sqlite3
from typing import Any, Dict, Optional, Sequence

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.gate_recall.contracts import SluiceGateRecallResult
from hydrogate.flow_feature_bridge.contracts import SluiceGateSignalBundle
from hydrogate.irrigation_scorer.contracts import SluiceGateRankingPlan
from hydrogate.irrigation_scorer.peak_shaving import hyd_select_entries


class SluiceGateRankerService:
    def __init__(self, hyd_conn: Optional[sqlite3.Connection] = None) -> None:
        self._hyd_conn = hyd_conn

    def is_hyd_breaker_tripped(self) -> bool:
        if self._hyd_conn is None:
            return False
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_state_json FROM hyd_runtime_state WHERE hyd_state_key = ?",
            ("hyd_experiment_breaker",),
        ).fetchone()
        return bool(json.loads(hyd_row[0]).get("tripped", False)) if hyd_row else False

    def trip_hyd_breaker(self, hyd_rsn: str, hyd_at: str) -> Dict[str, Any]:
        if self._hyd_conn is None:
            return {"tripped": True, "reason": hyd_rsn}
        hyd_doc = json.dumps({"tripped": True, "reason": hyd_rsn}, ensure_ascii=False)
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_runtime_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(hyd_state_key) DO UPDATE SET hyd_state_json=excluded.hyd_state_json, hyd_updated_at=excluded.hyd_updated_at",
                ("hyd_experiment_breaker", hyd_doc, hyd_at),
            )
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = hyd_generation + 1, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_at, "restriction"),
            )
        return {"tripped": True, "reason": hyd_rsn}

    def reset_hyd_breaker(self, hyd_at: str) -> Dict[str, Any]:
        if self._hyd_conn is None:
            return {"tripped": False}
        hyd_doc = json.dumps({"tripped": False, "reason": ""}, ensure_ascii=False)
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_runtime_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(hyd_state_key) DO UPDATE SET hyd_state_json=excluded.hyd_state_json, hyd_updated_at=excluded.hyd_updated_at",
                ("hyd_experiment_breaker", hyd_doc, hyd_at),
            )
        return {"tripped": False}

    def rank_hyd_candidates(
        self,
        hyd_rec: SluiceGateRecallResult,
        gate_units: Sequence[SluiceGateCatalogItem],
        hyd_bundle: SluiceGateSignalBundle,
        hyd_limit: int = 5,
        hyd_subj: str = "",
        hyd_layer: str = "",
        hyd_at: str = "2026-12-02T10:00:00Z",
    ) -> SluiceGateRankingPlan:
        if not hyd_rec.hyd_hits:
            hyd_ref = "HYD_REFUSED_NO_AUTHORIZED_EVIDENCE" if "feature_bridge" == "dialog_rag" else ""
            return SluiceGateRankingPlan(hyd_outcome_code=hyd_rec.hyd_status, hyd_entries=(), hyd_answer=hyd_ref)
        hyd_imap = {it.sluice_id: it for it in gate_units}
        hyd_ents = hyd_select_entries(hyd_rec.hyd_hits, hyd_imap, hyd_bundle.hyd_signals, hyd_limit=hyd_limit)
        return SluiceGateRankingPlan(hyd_outcome_code=hyd_rec.hyd_status, hyd_entries=tuple(hyd_ents))
