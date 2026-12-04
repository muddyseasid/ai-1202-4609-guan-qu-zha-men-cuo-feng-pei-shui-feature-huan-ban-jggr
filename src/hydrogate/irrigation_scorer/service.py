import json
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.gate_recall.contracts import SluiceGateRecallResult
from hydrogate.flow_feature_bridge.contracts import SluiceGateSignalBundle
from hydrogate.irrigation_scorer.contracts import SluiceGateRankingPlan
from hydrogate.irrigation_scorer.peak_shaving import hyd_select_entries
from hydrogate.meter_quarantine.contracts import (
    HYD_BASIS_NOMINAL,
    HYD_RANK_DEGRADED,
    HYD_RANK_MEASURED,
    HydFlowFeature,
)
from hydrogate.meter_quarantine.quarantine_features import (
    hyd_build_flow_features,
    hyd_evaluate_shift_feasibility,
    hyd_rank_by_flow,
)
from hydrogate.meter_quarantine.service import SluiceGateMeterQuarantineService


class SluiceGateRankerService:
    def __init__(
        self,
        hyd_conn: Optional[sqlite3.Connection] = None,
        hyd_quarantine: Optional[SluiceGateMeterQuarantineService] = None,
    ) -> None:
        self._hyd_conn = hyd_conn
        self._hyd_quarantine = hyd_quarantine or (
            SluiceGateMeterQuarantineService(hyd_conn) if hyd_conn is not None else None
        )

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

    def hyd_build_quarantine_plan(
        self,
        gate_units: Sequence[SluiceGateCatalogItem],
        hyd_readings: Sequence[Any],
        hyd_at: str,
        hyd_demand_m3h: float,
        hyd_limit: int,
        hyd_candidate_ids: Optional[Sequence[str]] = None,
    ) -> SluiceGateRankingPlan:
        """M8 隔离感知排序：报警闸口剔除候选，隔离读数不参与标准化，缺测整组降级标称。"""
        assert self._hyd_quarantine is not None
        scope = list(gate_units)
        if hyd_candidate_ids is not None:
            wanted = set(hyd_candidate_ids)
            scope = [g for g in gate_units if g.sluice_id in wanted]

        features, decisions, ranking_mode = hyd_build_flow_features(
            scope,
            list(hyd_readings),
            self._hyd_quarantine,
            hyd_at,
        )

        if not features:
            return SluiceGateRankingPlan(
                hyd_outcome_code="HYD_NO_FEASIBLE_GATE_AFTER_QUARANTINE",
                hyd_ranking_mode=ranking_mode,
                hyd_quarantine_decisions=tuple(decisions),
                hyd_shift_demand_m3h=float(hyd_demand_m3h),
                hyd_answer="HYD_NO_FEASIBLE_GATE_AFTER_QUARANTINE",
            )

        ranked_features: List[HydFlowFeature] = hyd_rank_by_flow(features, hyd_limit=hyd_limit)
        feasibility = hyd_evaluate_shift_feasibility(ranked_features, hyd_demand_m3h)

        imap = {g.sluice_id: g for g in scope}
        entries = []
        for rank_idx, feat in enumerate(ranked_features):
            gate = imap[feat.sluice_id]
            entries.append(
                {
                    "sluice_id": gate.sluice_id,
                    "sluice_title": gate.sluice_title,
                    "canal_branch": gate.canal_branch,
                    "hyd_score": feat.hyd_zscore,
                    "hyd_prob": 0.0,
                    "hyd_sig_val": feat.hyd_feature_value,
                    "hyd_sig_src": feat.hyd_source_kind,
                    "hyd_fb_reason": feat.hyd_fallback_reason,
                    "hyd_dec_reason": (
                        "HYD_DEGRADED_NOMINAL_UNVERIFIED"
                        if feat.hyd_basis == HYD_BASIS_NOMINAL
                        else "HYD_MEASURED_RANKED"
                    ),
                    "hyd_basis": feat.hyd_basis,
                    "hyd_rank": rank_idx,
                }
            )

        outcome = "HYD_OK" if feasibility.hyd_feasible else "HYD_SHIFT_DEMAND_UNMET"
        if ranking_mode == HYD_RANK_DEGRADED and feasibility.hyd_feasible:
            outcome = "HYD_DEGRADED_NOMINAL_PLAN"
        if not feasibility.hyd_feasible:
            outcome = "HYD_SHIFT_DEMAND_UNMET"

        return SluiceGateRankingPlan(
            hyd_outcome_code=outcome,
            hyd_entries=tuple(self._hyd_to_ranked_entries(entries)),
            hyd_ranking_mode=ranking_mode,
            hyd_feasibility=feasibility,
            hyd_quarantine_decisions=tuple(decisions),
            hyd_shift_demand_m3h=float(hyd_demand_m3h),
        )

    @staticmethod
    def _hyd_to_ranked_entries(raw: Sequence[Dict[str, Any]]) -> List[Any]:
        from hydrogate.irrigation_scorer.contracts import SluiceGateRankedEntry

        out: List[SluiceGateRankedEntry] = []
        total = len(raw)
        for idx, row in enumerate(raw):
            # 线性概率仅用于保持既有契约字段（概率和为 1），排序以 hyd_score 为准。
            prob = (total - idx) / max(1, total * (total + 1) / 2) if total else 0.0
            out.append(
                SluiceGateRankedEntry(
                    sluice_id=row["sluice_id"],
                    sluice_title=row["sluice_title"],
                    canal_branch=row["canal_branch"],
                    hyd_score=float(row["hyd_score"]),
                    hyd_prob=float(prob),
                    hyd_sig_val=float(row["hyd_sig_val"]),
                    hyd_sig_src=row["hyd_sig_src"],
                    hyd_fb_reason=row["hyd_fb_reason"],
                    hyd_dec_reason=row["hyd_dec_reason"],
                )
            )
        return out

    def rank_hyd_candidates(
        self,
        hyd_rec: SluiceGateRecallResult,
        gate_units: Sequence[SluiceGateCatalogItem],
        hyd_bundle: SluiceGateSignalBundle,
        hyd_limit: int = 5,
        hyd_subj: str = "",
        hyd_layer: str = "",
        hyd_at: str = "2026-12-02T10:00:00Z",
        hyd_demand_m3h: float = 0.0,
        hyd_readings: Optional[Sequence[Any]] = None,
    ) -> SluiceGateRankingPlan:
        if not hyd_rec.hyd_hits:
            hyd_ref = "HYD_REFUSED_NO_AUTHORIZED_EVIDENCE" if "feature_bridge" == "dialog_rag" else ""
            return SluiceGateRankingPlan(hyd_outcome_code=hyd_rec.hyd_status, hyd_entries=(), hyd_answer=hyd_ref)

        # M8：存在报警隔离记录、复位冷却或显式当班需水时，启用隔离感知双轨排序。
        hyd_has_meter_history = bool(self._hyd_quarantine.list_hyd_meter_states()) if self._hyd_quarantine else False
        if self._hyd_quarantine is not None and (
            hyd_has_meter_history
            or hyd_bundle.hyd_quarantined_ids
            or hyd_demand_m3h > 0
            or any(m.get("meter_state") != "normal" for m in hyd_bundle.hyd_meter_states)
        ):
            candidate_ids = [h.sluice_id for h in hyd_rec.hyd_hits]
            plan = self.hyd_build_quarantine_plan(
                gate_units=gate_units,
                hyd_readings=list(hyd_readings or ()),
                hyd_at=hyd_at,
                hyd_demand_m3h=float(hyd_demand_m3h),
                hyd_limit=hyd_limit,
                hyd_candidate_ids=candidate_ids,
            )
            return plan

        hyd_imap = {it.sluice_id: it for it in gate_units}
        hyd_ents = hyd_select_entries(hyd_rec.hyd_hits, hyd_imap, hyd_bundle.hyd_signals, hyd_limit=hyd_limit)
        return SluiceGateRankingPlan(
            hyd_outcome_code=hyd_rec.hyd_status,
            hyd_entries=tuple(hyd_ents),
            hyd_ranking_mode=HYD_RANK_MEASURED,
        )
