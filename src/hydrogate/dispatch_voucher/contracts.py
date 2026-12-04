from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class SluiceGateEditionVector:
    hyd_lex_g: int
    hyd_cat_g: int
    hyd_res_g: int
    hyd_tel_g: int

    def serialize_hyd_editions(self) -> Dict[str, int]:
        return {
            "lexicon": self.hyd_lex_g,
            "catalog": self.hyd_cat_g,
            "restriction": self.hyd_res_g,
            "telemetry": self.hyd_tel_g,
        }


@dataclass(frozen=True)
class WaterVoucher:
    hyd_receipt_id: str
    hyd_issued_at: str
    hyd_query_text: str
    hyd_outcome_code: str
    hyd_editions: SluiceGateEditionVector
    hyd_edition_digest: str
    hyd_item_ids: Tuple[str, ...] = field(default_factory=tuple)
    hyd_feedback_cnt: int = 0

    def serialize_hyd_receipt(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.hyd_receipt_id,
            "issued_at": self.hyd_issued_at,
            "query_text": self.hyd_query_text,
            "outcome_code": self.hyd_outcome_code,
            "editions": self.hyd_editions.serialize_hyd_editions(),
            "edition_digest": self.hyd_edition_digest,
            "item_ids": list(self.hyd_item_ids),
            "feedback_count": self.hyd_feedback_cnt,
        }


@dataclass(frozen=True)
class SluiceGateReceiptCheck:
    hyd_receipt_id: str
    hyd_valid: bool
    hyd_block_reason: str
    hyd_mismatched: Tuple[str, ...] = field(default_factory=tuple)
    hyd_bound_ed: Dict[str, int] = field(default_factory=dict)
    hyd_live_ed: Dict[str, int] = field(default_factory=dict)

    def serialize_hyd_check(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.hyd_receipt_id,
            "valid": self.hyd_valid,
            "reason_code": self.hyd_block_reason,
            "mismatched_slots": list(self.hyd_mismatched),
            "bound_editions": dict(self.hyd_bound_ed),
            "live_editions": dict(self.hyd_live_ed),
        }
