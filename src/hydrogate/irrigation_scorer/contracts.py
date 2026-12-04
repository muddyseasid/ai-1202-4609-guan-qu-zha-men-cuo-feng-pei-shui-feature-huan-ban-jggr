from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from hydrogate.meter_quarantine.contracts import (
    HYD_RANK_MEASURED,
    HydPlanFeasibility,
    HydQuarantineDecision,
)


@dataclass(frozen=True)
class SluiceGateRankedEntry:
    sluice_id: str
    sluice_title: str
    canal_branch: str
    hyd_score: float
    hyd_prob: float
    hyd_sig_val: float
    hyd_sig_src: str
    hyd_fb_reason: str
    hyd_dec_reason: str
    hyd_ood: bool = False
    hyd_exp_arm: str = ""
    hyd_quote: str = ""
    hyd_qstart: int = -1
    hyd_qend: int = -1
    hyd_members: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_hyd_entry(self) -> Dict[str, Any]:
        hyd_out: Dict[str, Any] = {
            "sluice_id": self.sluice_id,
            "title": self.sluice_title,
            "canal_branch": self.canal_branch,
            "final_score": round(self.hyd_score, 6),
            "calibrated_prob": round(self.hyd_prob, 6),
            "signal": {
                "value": round(self.hyd_sig_val, 6),
                "unit": "m3/h",
                "source": self.hyd_sig_src,
                "fallback_reason": self.hyd_fb_reason,
            },
            "decision_reason": self.hyd_dec_reason,
            "ood_rejected": self.hyd_ood,
        }
        if self.hyd_exp_arm:
            hyd_out["assigned_arm"] = self.hyd_exp_arm
        if self.hyd_quote:
            hyd_out["citation"] = {
                "quote": self.hyd_quote,
                "start": self.hyd_qstart,
                "end": self.hyd_qend,
            }
        if self.hyd_members:
            hyd_out["cluster_members"] = list(self.hyd_members)
        return hyd_out


@dataclass(frozen=True)
class SluiceGateRankingPlan:
    hyd_outcome_code: str
    hyd_entries: Tuple[SluiceGateRankedEntry, ...] = field(default_factory=tuple)
    hyd_quotas: Dict[str, int] = field(default_factory=dict)
    hyd_exp_arm: str = ""
    hyd_tripped: bool = False
    hyd_trip_msg: str = ""
    hyd_answer: str = ""
    hyd_ranking_mode: str = HYD_RANK_MEASURED
    hyd_feasibility: HydPlanFeasibility | None = None
    hyd_quarantine_decisions: Tuple[HydQuarantineDecision, ...] = field(default_factory=tuple)
    hyd_shift_demand_m3h: float = 0.0
    hyd_degraded_snapshot_id: str = ""

    def serialize_hyd_plan(self) -> Dict[str, Any]:
        return {
            "outcome_code": self.hyd_outcome_code,
            "sluice_plans": [e.serialize_hyd_entry() for e in self.hyd_entries],
            "quota_allocation": dict(self.hyd_quotas),
            "experiment_arm": self.hyd_exp_arm,
            "breaker_tripped": self.hyd_tripped,
            "breaker_reason": self.hyd_trip_msg,
            "grounded_answer": self.hyd_answer,
            "ranking_mode": self.hyd_ranking_mode,
            "shift_demand_m3h": round(self.hyd_shift_demand_m3h, 6),
            "feasibility": self.hyd_feasibility.serialize_hyd_feasibility() if self.hyd_feasibility else None,
            "quarantine_decisions": [d.serialize_hyd_decision() for d in self.hyd_quarantine_decisions],
            "degraded_snapshot_id": self.hyd_degraded_snapshot_id,
        }
