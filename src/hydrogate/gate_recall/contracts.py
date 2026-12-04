from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class SluiceGateRecallHit:
    sluice_id: str
    hyd_bm25: float
    hyd_sec_raw: float
    hyd_rrf: float
    hyd_ips: float
    hyd_matched: Tuple[str, ...]
    hyd_ch_note: str
    hyd_tier: int = 0

    def serialize_hyd_hit(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "bm25_raw": round(self.hyd_bm25, 6),
            "secondary_raw": round(self.hyd_sec_raw, 6),
            "rrf_score": round(self.hyd_rrf, 6),
            "ips_weight": round(self.hyd_ips, 6),
            "matched_terms": list(self.hyd_matched),
            "channel_note": self.hyd_ch_note,
            "relaxation_tier": self.hyd_tier,
        }


@dataclass(frozen=True)
class SluiceGateRecallResult:
    hyd_status: str
    hyd_tier_used: int
    hyd_trace: Tuple[str, ...] = field(default_factory=tuple)
    hyd_hits: Tuple[SluiceGateRecallHit, ...] = field(default_factory=tuple)

    def serialize_hyd_recall(self) -> Dict[str, Any]:
        return {
            "status_code": self.hyd_status,
            "relaxation_tier": self.hyd_tier_used,
            "relaxation_trace": list(self.hyd_trace),
            "hits": [h.serialize_hyd_hit() for h in self.hyd_hits],
        }
