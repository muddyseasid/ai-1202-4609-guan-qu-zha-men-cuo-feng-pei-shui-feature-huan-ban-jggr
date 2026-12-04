import hashlib
import math
from typing import Dict, List, Sequence, Tuple

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.gate_recall.contracts import SluiceGateRecallHit
from hydrogate.flow_feature_bridge.contracts import SluiceGateResolvedSignal
from hydrogate.irrigation_scorer.contracts import SluiceGateRankedEntry


def hyd_stable_softmax(hyd_logits: Sequence[float], hyd_temp: float = 1.0) -> List[float]:
    if not hyd_logits:
        return []
    hyd_t = max(1e-6, float(hyd_temp))
    hyd_sc = [float(x) / hyd_t for x in hyd_logits]
    hyd_pk = max(hyd_sc)
    hyd_ex = [math.exp(x - hyd_pk) for x in hyd_sc]
    hyd_dn = sum(hyd_ex)
    if hyd_dn <= 0.0:
        return [1.0 / len(hyd_logits) for _ in hyd_logits]
    return [v / hyd_dn for v in hyd_ex]


def hyd_select_entries(
    hyd_hits: Sequence[SluiceGateRecallHit],
    hyd_imap: Dict[str, SluiceGateCatalogItem],
    hyd_smap: Dict[str, SluiceGateResolvedSignal],
    hyd_limit: int,
) -> List[SluiceGateRankedEntry]:
    hyd_sc: List[Tuple[float, SluiceGateCatalogItem, SluiceGateRecallHit, SluiceGateResolvedSignal]] = []
    for hyd_hit in hyd_hits:
        gate_unit = hyd_imap[hyd_hit.sluice_id]
        hyd_sig = hyd_smap[hyd_hit.sluice_id]
        hyd_tp = hyd_hit.hyd_tier * 0.25
        hyd_val = (hyd_hit.hyd_rrf * 32.0) + (gate_unit.hyd_base_score * 1.2) + max(-0.4, min(0.4, hyd_sig.hyd_zscore * 0.15)) - hyd_tp
        hyd_sc.append((hyd_val, gate_unit, hyd_hit, hyd_sig))
    hyd_sc.sort(key=lambda r: (-r[0], r[1].sluice_id))
    hyd_prs = hyd_stable_softmax([r[0] for r in hyd_sc], hyd_temp=1.0)
    hyd_res: List[SluiceGateRankedEntry] = []
    for hyd_idx, (hyd_val, gate_unit, hyd_hit, hyd_sig) in enumerate(hyd_sc[:hyd_limit]):
        hyd_rsn = "HYD_RELAXED_RANKED" if hyd_hit.hyd_tier > 0 else "HYD_DIRECT_RANKED"
        hyd_res.append(
            SluiceGateRankedEntry(
                sluice_id=gate_unit.sluice_id,
                sluice_title=gate_unit.sluice_title,
                canal_branch=gate_unit.canal_branch,
                hyd_score=hyd_val,
                hyd_prob=hyd_prs[hyd_idx],
                hyd_sig_val=hyd_sig.hyd_canon_val,
                hyd_sig_src=hyd_sig.hyd_src_kind,
                hyd_fb_reason=hyd_sig.hyd_fb_reason,
                hyd_dec_reason=hyd_rsn,
            )
        )
    return hyd_res

