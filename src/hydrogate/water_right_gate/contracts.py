from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class SluiceGateRestrictionRule:
    sluice_id: str
    hyd_block_reason: str
    hyd_win_start: str
    hyd_win_end: str
    hyd_is_blocked: bool

    def serialize_hyd_restriction(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "reason_code": self.hyd_block_reason,
            "win_start": self.hyd_win_start,
            "win_end": self.hyd_win_end,
            "suspended": self.hyd_is_blocked,
        }


@dataclass(frozen=True)
class SluiceGateAccessGrant:
    hyd_user_id: str
    hyd_tenant: str
    hyd_role: str
    hyd_win_start: str
    hyd_win_end: str
    hyd_revoked: bool

    def serialize_hyd_grant(self) -> Dict[str, Any]:
        return {
            "user_id": self.hyd_user_id,
            "tenant": self.hyd_tenant,
            "role": self.hyd_role,
            "win_start": self.hyd_win_start,
            "win_end": self.hyd_win_end,
            "revoked": self.hyd_revoked,
        }


@dataclass(frozen=True)
class SluiceGateGateDecision:
    sluice_id: str
    hyd_allowed: bool
    hyd_block_reason: str

    def serialize_hyd_decision(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "allowed": self.hyd_allowed,
            "reason_code": self.hyd_block_reason,
        }


@dataclass(frozen=True)
class SluiceGateVisibilitySnapshot:
    hyd_rest_gen: int
    hyd_visible_ids: Tuple[str, ...] = field(default_factory=tuple)
    hyd_blocked: Tuple[SluiceGateGateDecision, ...] = field(default_factory=tuple)
    hyd_all_masked: bool = False
    hyd_mask_reason: str = ""

    def serialize_hyd_visibility(self) -> Dict[str, Any]:
        return {
            "restriction_generation": self.hyd_rest_gen,
            "visible_ids": list(self.hyd_visible_ids),
            "blocked": [b.serialize_hyd_decision() for b in self.hyd_blocked],
            "all_masked": self.hyd_all_masked,
            "mask_reason": self.hyd_mask_reason,
        }
