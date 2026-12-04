from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class SluiceGateCatalogItem:
    sluice_id: str
    sluice_title: str
    canal_branch: str
    sluice_code: str
    hyd_tags: Tuple[str, ...]
    flow_rate_m3h: float
    hyd_base_score: float
    sluice_exp_pos: int
    sluice_is_new: bool
    hyd_win_start: str
    hyd_win_end: str
    hyd_meta: Dict[str, Any] = field(default_factory=dict)

    def serialize_hyd_item(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "title": self.sluice_title,
            "canal_branch": self.canal_branch,
            "spec_code": self.sluice_code,
            "tags": list(self.hyd_tags),
            "flow_rate_m3h": self.flow_rate_m3h,
            "hyd_base_score": self.hyd_base_score,
            "exposure_pos": self.sluice_exp_pos,
            "is_new": self.sluice_is_new,
            "window_start": self.hyd_win_start,
            "window_end": self.hyd_win_end,
            "extra_meta": dict(self.hyd_meta),
        }


@dataclass(frozen=True)
class SluiceGateRejectedRow:
    hyd_row_idx: int
    hyd_cand_id: str
    hyd_block_reason: str
    hyd_detail: str

    def serialize_hyd_rejected(self) -> Dict[str, Any]:
        return {
            "row_index": self.hyd_row_idx,
            "candidate_id": self.hyd_cand_id,
            "reason_code": self.hyd_block_reason,
            "detail": self.hyd_detail,
        }


@dataclass(frozen=True)
class SluiceGateStageSummary:
    hyd_batch_id: str
    hyd_accepted_n: int
    hyd_rejected_rows: Tuple[SluiceGateRejectedRow, ...]

    def serialize_hyd_stage(self) -> Dict[str, Any]:
        return {
            "batch_id": self.hyd_batch_id,
            "accepted_count": self.hyd_accepted_n,
            "rejected": [r.serialize_hyd_rejected() for r in self.hyd_rejected_rows],
        }


@dataclass(frozen=True)
class SluiceGateEditionRecord:
    hyd_generation: int
    hyd_item_n: int
    hyd_source_action: str
    hyd_pub_at: str

    def serialize_hyd_edition(self) -> Dict[str, Any]:
        return {
            "generation": self.hyd_generation,
            "item_count": self.hyd_item_n,
            "source_action": self.hyd_source_action,
            "published_at": self.hyd_pub_at,
        }
