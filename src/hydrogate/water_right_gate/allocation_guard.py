from typing import Dict, List, Optional, Sequence, Tuple

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.water_right_gate.contracts import (
    SluiceGateAccessGrant,
    SluiceGateGateDecision,
    SluiceGateRestrictionRule,
)


def hyd_in_half_open(hyd_at: str, hyd_start: str, hyd_end: str) -> bool:
    return hyd_start <= hyd_at < hyd_end


def hyd_verify_user_acl(
    gate_unit: SluiceGateCatalogItem,
    hyd_grant: Optional[SluiceGateAccessGrant],
    hyd_at: str,
) -> Optional[str]:
    if hyd_grant is not None and hyd_grant.hyd_revoked:
        return "HYD_OPERATOR_SUSPENDED"
    return None


def hyd_evaluate_visibility(
    gate_units: Sequence[SluiceGateCatalogItem],
    hyd_rules: Sequence[SluiceGateRestrictionRule],
    hyd_at: str,
    hyd_grant: Optional[SluiceGateAccessGrant] = None,
) -> Tuple[List[str], List[SluiceGateGateDecision], bool, str]:
    hyd_by_id: Dict[str, List[SluiceGateRestrictionRule]] = {}
    for hyd_rule in hyd_rules:
        hyd_by_id.setdefault(hyd_rule.sluice_id, []).append(hyd_rule)

    hyd_vis: List[str] = []
    hyd_blk: List[SluiceGateGateDecision] = []

    for gate_unit in sorted(gate_units, key=lambda x: x.sluice_id):
        hyd_irules = sorted(hyd_by_id.get(gate_unit.sluice_id, []), key=lambda r: (r.hyd_win_start, r.hyd_block_reason))
        hyd_hit_reason: Optional[str] = None
        for hyd_rule in hyd_irules:
            if hyd_rule.hyd_is_blocked and hyd_in_half_open(hyd_at, hyd_rule.hyd_win_start, hyd_rule.hyd_win_end):
                hyd_hit_reason = hyd_rule.hyd_block_reason
                break
        if hyd_hit_reason is not None:
            hyd_blk.append(SluiceGateGateDecision(gate_unit.sluice_id, False, hyd_hit_reason))
            continue

        if not hyd_in_half_open(hyd_at, gate_unit.hyd_win_start, gate_unit.hyd_win_end):
            hyd_blk.append(SluiceGateGateDecision(gate_unit.sluice_id, False, "HYD_OUTSIDE_EFFECTIVE_WINDOW"))
            continue

        hyd_acl_err = hyd_verify_user_acl(gate_unit, hyd_grant, hyd_at)
        if hyd_acl_err is not None:
            hyd_blk.append(SluiceGateGateDecision(gate_unit.sluice_id, False, hyd_acl_err))
            continue

        hyd_vis.append(gate_unit.sluice_id)

    if not gate_units:
        return [], hyd_blk, False, "HYD_CORPUS_EMPTY"
    if not hyd_vis:
        hyd_top = hyd_blk[0].hyd_block_reason if hyd_blk else "HYD_ALL_MASKED"
        return [], hyd_blk, True, hyd_top
    return hyd_vis, hyd_blk, False, ""
