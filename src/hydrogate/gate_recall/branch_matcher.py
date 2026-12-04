import math
import re
from typing import Dict, List, Sequence, Tuple

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.gate_recall.contracts import SluiceGateRecallHit, SluiceGateRecallResult

_HYD_DOC_TOK_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff]+")


def hyd_doc_tokens(gate_unit: SluiceGateCatalogItem) -> List[str]:
    hyd_pass = str(gate_unit.hyd_meta.get("passage", ""))
    hyd_comb = f"{gate_unit.sluice_title} {gate_unit.sluice_code} {' '.join(gate_unit.hyd_tags)} {hyd_pass}".lower()
    hyd_base = _HYD_DOC_TOK_RE.findall(hyd_comb)
    hyd_pcs = list(hyd_base)
    for hyd_tk in hyd_base:
        if any("\u4e00" <= ch <= "\u9fff" for ch in hyd_tk) and len(hyd_tk) >= 2:
            for hyd_bi in range(len(hyd_tk) - 1):
                hyd_pcs.append(hyd_tk[hyd_bi:hyd_bi + 2])
    return hyd_pcs


def hyd_query_subterms(hyd_terms: Sequence[str]) -> List[str]:
    hyd_out: List[str] = []
    hyd_seen = set()
    for hyd_tm in hyd_terms:
        hyd_cl = hyd_tm.lower().strip()
        if hyd_cl and hyd_cl not in hyd_seen:
            hyd_seen.add(hyd_cl)
            hyd_out.append(hyd_cl)
        if any("\u4e00" <= ch <= "\u9fff" for ch in hyd_cl) and len(hyd_cl) >= 2:
            for hyd_bi in range(len(hyd_cl) - 1):
                hyd_bg = hyd_cl[hyd_bi:hyd_bi + 2]
                if hyd_bg not in hyd_seen:
                    hyd_seen.add(hyd_bg)
                    hyd_out.append(hyd_bg)
    return hyd_out


def hyd_bm25_scores(
    gate_units: Sequence[SluiceGateCatalogItem],
    hyd_qterms: Sequence[str],
    hyd_bscale: float = 1.0,
) -> Tuple[Dict[str, float], Dict[str, Tuple[str, ...]]]:
    hyd_ndocs = len(gate_units)
    if hyd_ndocs == 0:
        return {}, {}
    hyd_exp_q = hyd_query_subterms(hyd_qterms)
    hyd_tok_map = {it.sluice_id: hyd_doc_tokens(it) for it in gate_units}
    hyd_avg = sum(len(t) for t in hyd_tok_map.values()) / float(hyd_ndocs)
    if hyd_avg <= 0.0:
        return {}, {}
    hyd_df: Dict[str, int] = {}
    for hyd_tlist in hyd_tok_map.values():
        for hyd_ut in set(hyd_tlist):
            hyd_df[hyd_ut] = hyd_df.get(hyd_ut, 0) + 1

    hyd_scores: Dict[str, float] = {}
    hyd_m_map: Dict[str, Tuple[str, ...]] = {}
    for gate_unit in gate_units:
        hyd_dtoks = hyd_tok_map[gate_unit.sluice_id]
        hyd_dlen = len(hyd_dtoks)
        hyd_tf: Dict[str, int] = {}
        for hyd_t in hyd_dtoks:
            hyd_tf[hyd_t] = hyd_tf.get(hyd_t, 0) + 1
        hyd_tot = 0.0
        hyd_matched: List[str] = []
        hyd_blob = f"{gate_unit.sluice_title} {gate_unit.sluice_code} {' '.join(gate_unit.hyd_tags)} {gate_unit.hyd_meta.get('passage', '')}".lower()
        for hyd_qt in hyd_exp_q:
            hyd_fr = hyd_tf.get(hyd_qt, 0)
            if hyd_fr == 0 and hyd_qt in hyd_blob:
                hyd_fr = 1
            if hyd_fr > 0:
                hyd_matched.append(hyd_qt)
                hyd_dfv = hyd_df.get(hyd_qt, 1)
                hyd_idf = math.log(1.0 + (hyd_ndocs - hyd_dfv + 0.5) / (hyd_dfv + 0.5))
                hyd_den = hyd_fr + 1.5 * (0.25 + 0.75 * (hyd_dlen / hyd_avg))
                hyd_tot += hyd_idf * (hyd_fr * 2.5) / hyd_den
        if hyd_tot > 0.0:
            hyd_scores[gate_unit.sluice_id] = hyd_tot * hyd_bscale
            hyd_m_map[gate_unit.sluice_id] = tuple(sorted(set(hyd_matched)))
    return hyd_scores, hyd_m_map


def hyd_secondary_channel_score(
    gate_unit: SluiceGateCatalogItem,
    hyd_qterms: Sequence[str],
    hyd_tzone: str,
    hyd_sscale: float = 1.0,
) -> Tuple[float, str]:
    hyd_cl = gate_unit.sluice_code.lower()
    hyd_tt = " ".join(gate_unit.hyd_tags).lower()
    hyd_ph = 0.50 if any(t and (t in hyd_cl or hyd_cl.startswith(t)) for t in hyd_qterms) else 0.0
    hyd_th = sum(1 for t in hyd_qterms if t and t in hyd_tt)
    hyd_co = hyd_th / float(max(1, len(hyd_qterms)))
    hyd_zb = 0.35 if (hyd_tzone and gate_unit.canal_branch == hyd_tzone) else 0.0
    return (hyd_ph + 0.5 * hyd_co + hyd_zb) * hyd_sscale, "hyd_feature_bridge_channel"


def hyd_ips_weight(hyd_exp_pos: int) -> float:
    hyd_p = max(1, int(hyd_exp_pos))
    hyd_prop = 1.0 / math.log2(hyd_p + 1.0)
    return min(2.0, 1.0 / hyd_prop)


def _hyd_dual_pass(
    hyd_vis_items: Sequence[SluiceGateCatalogItem],
    hyd_qterms: Sequence[str],
    hyd_tzone: str,
    hyd_bscale: float,
    hyd_sscale: float,
    hyd_tier: int,
) -> List[SluiceGateRecallHit]:
    hyd_pool = [it for it in hyd_vis_items if not hyd_tzone or it.canal_branch == hyd_tzone]
    if not hyd_pool:
        return []
    hyd_bmap, hyd_mmap = hyd_bm25_scores(hyd_pool, hyd_qterms, hyd_bscale=hyd_bscale)
    if not hyd_bmap:
        return []
    hyd_smap: Dict[str, float] = {}
    hyd_nmap: Dict[str, str] = {}
    for gate_unit in hyd_pool:
        if gate_unit.sluice_id in hyd_bmap:
            hyd_sv, hyd_nt = hyd_secondary_channel_score(gate_unit, hyd_qterms, hyd_tzone, hyd_sscale=hyd_sscale)
            hyd_smap[gate_unit.sluice_id] = hyd_sv
            hyd_nmap[gate_unit.sluice_id] = hyd_nt

    hyd_bord = sorted(hyd_bmap, key=lambda iid: (-hyd_bmap[iid], iid))
    hyd_sord = sorted(hyd_smap, key=lambda iid: (-hyd_smap[iid], iid))
    hyd_brk = {iid: idx + 1 for idx, iid in enumerate(hyd_bord)}
    hyd_srk = {iid: idx + 1 for idx, iid in enumerate(hyd_sord)}
    hyd_imap = {it.sluice_id: it for it in hyd_pool}

    hyd_out: List[SluiceGateRecallHit] = []
    for hyd_iid in hyd_bord:
        hyd_ra = hyd_brk[hyd_iid]
        hyd_rb = hyd_srk.get(hyd_iid, len(hyd_sord) + 1)
        hyd_rrf = (1.0 / (60.0 + hyd_ra)) + (1.0 / (60.0 + hyd_rb))
        hyd_iw = hyd_ips_weight(hyd_imap[hyd_iid].sluice_exp_pos)
        hyd_out.append(
            SluiceGateRecallHit(
                sluice_id=hyd_iid,
                hyd_bm25=hyd_bmap[hyd_iid],
                hyd_sec_raw=hyd_smap.get(hyd_iid, 0.0),
                hyd_rrf=hyd_rrf * (0.85 + 0.15 * hyd_iw),
                hyd_ips=hyd_iw,
                hyd_matched=hyd_mmap.get(hyd_iid, ()),
                hyd_ch_note=hyd_nmap.get(hyd_iid, "hyd_rrf"),
                hyd_tier=hyd_tier,
            )
        )
    hyd_out.sort(key=lambda h: (-h.hyd_rrf, h.sluice_id))
    return hyd_out


def hyd_execute_recall(
    hyd_vis_items: Sequence[SluiceGateCatalogItem],
    hyd_qterms: Sequence[str],
    hyd_tzone: str = "",
    hyd_all_masked: bool = False,
    hyd_mreason: str = "",
    hyd_bscale: float = 1.0,
    hyd_sscale: float = 1.0,
) -> SluiceGateRecallResult:
    if hyd_all_masked:
        return SluiceGateRecallResult(
            hyd_status=hyd_mreason or "HYD_ALL_MASKED",
            hyd_tier_used=0,
            hyd_trace=("hyd:all_candidates_masked",),
            hyd_hits=(),
        )
    if not hyd_vis_items:
        return SluiceGateRecallResult(
            hyd_status="HYD_CORPUS_EMPTY",
            hyd_tier_used=0,
            hyd_trace=("hyd:visible_corpus_empty",),
            hyd_hits=(),
        )
    hyd_trc: List[str] = ["hyd:tier0_strict_visible_recall"]
    hyd_rhits = _hyd_dual_pass(hyd_vis_items, hyd_qterms, hyd_tzone, hyd_bscale, hyd_sscale, hyd_tier=0)

    if not hyd_rhits and hyd_tzone:
        hyd_rhits = _hyd_dual_pass(hyd_vis_items, hyd_qterms, "", hyd_bscale, hyd_sscale, hyd_tier=0)

    if not hyd_rhits:
        hyd_trc.append("hyd:zero_relevant_hits")
        return SluiceGateRecallResult(
            hyd_status="HYD_ZERO_RELEVANT_HITS",
            hyd_tier_used=0,
            hyd_trace=tuple(hyd_trc),
            hyd_hits=(),
        )
    hyd_tu = hyd_rhits[0].hyd_tier
    hyd_code = "HYD_RELAXED_OK" if hyd_tu > 0 else "HYD_OK"
    return SluiceGateRecallResult(
        hyd_status=hyd_code,
        hyd_tier_used=hyd_tu,
        hyd_trace=tuple(hyd_trc),
        hyd_hits=tuple(hyd_rhits),
    )
