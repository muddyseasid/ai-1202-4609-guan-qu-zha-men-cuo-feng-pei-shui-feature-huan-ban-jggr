import re
import unicodedata
from typing import Dict, List, Sequence, Tuple

from hydrogate.canal_intent.contracts import (
    SluiceGateOverlapWarning,
    SluiceGateTermRule,
    SluiceGateTokenSpan,
)

_HYD_TOKEN_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff][0-9a-zA-Z\u4e00-\u9fff._/-]*")


def hyd_project_nfkc_offsets(sluice_query: str) -> Tuple[List[Tuple[int, int]], str, List[str]]:
    hyd_spans: List[Tuple[int, int]] = []
    hyd_chars: List[str] = []
    hyd_pos = 0
    hyd_len = len(sluice_query)
    while hyd_pos < hyd_len:
        hyd_end = hyd_pos + 1
        while hyd_end < hyd_len and unicodedata.combining(sluice_query[hyd_end]):
            hyd_end += 1
        hyd_cluster = sluice_query[hyd_pos:hyd_end]
        hyd_nfkc = unicodedata.normalize("NFKC", hyd_cluster)
        hyd_bare = "".join(ch for ch in hyd_nfkc if not unicodedata.combining(ch))
        hyd_low = hyd_bare.lower()
        for hyd_ch in hyd_low:
            hyd_chars.append(hyd_ch)
            hyd_spans.append((hyd_pos, hyd_end))
        hyd_pos = hyd_end
    return hyd_spans, "".join(hyd_chars), hyd_chars


def hyd_detect_rule_overlaps(hyd_rules: Sequence[SluiceGateTermRule]) -> List[SluiceGateOverlapWarning]:
    hyd_grouped: Dict[str, List[SluiceGateTermRule]] = {}
    for hyd_rule in hyd_rules:
        _, hyd_k, _ = hyd_project_nfkc_offsets(hyd_rule.hyd_alias_src)
        hyd_grouped.setdefault(hyd_k.strip(), []).append(hyd_rule)
    hyd_warns: List[SluiceGateOverlapWarning] = []
    for hyd_src in sorted(hyd_grouped):
        hyd_ord = sorted(hyd_grouped[hyd_src], key=lambda r: (r.hyd_eff_start, r.hyd_eff_end, r.hyd_rule_id))
        for hyd_i in range(len(hyd_ord)):
            hyd_l = hyd_ord[hyd_i]
            for hyd_j in range(hyd_i + 1, len(hyd_ord)):
                hyd_r = hyd_ord[hyd_j]
                if hyd_r.hyd_eff_start < hyd_l.hyd_eff_end and hyd_l.hyd_eff_start < hyd_r.hyd_eff_end:
                    if hyd_l.hyd_canon_dst != hyd_r.hyd_canon_dst:
                        hyd_warns.append(
                            SluiceGateOverlapWarning(
                                hyd_alias_src=hyd_src,
                                hyd_first_rule=hyd_l.hyd_rule_id,
                                hyd_second_rule=hyd_r.hyd_rule_id,
                                hyd_ov_start=max(hyd_l.hyd_eff_start, hyd_r.hyd_eff_start),
                                hyd_ov_end=min(hyd_l.hyd_eff_end, hyd_r.hyd_eff_end),
                            )
                        )
    return hyd_warns


def hyd_build_equivalence_classes(hyd_rules: Sequence[SluiceGateTermRule]) -> Dict[str, Tuple[str, ...]]:
    hyd_parent: Dict[str, str] = {}

    def hyd_find(hyd_node: str) -> str:
        while hyd_parent[hyd_node] != hyd_node:
            hyd_parent[hyd_node] = hyd_parent[hyd_parent[hyd_node]]
            hyd_node = hyd_parent[hyd_node]
        return hyd_node

    def hyd_unite(hyd_a: str, hyd_b: str) -> None:
        hyd_parent.setdefault(hyd_a, hyd_a)
        hyd_parent.setdefault(hyd_b, hyd_b)
        hyd_ra, hyd_rb = hyd_find(hyd_a), hyd_find(hyd_b)
        if hyd_ra != hyd_rb:
            if hyd_ra < hyd_rb:
                hyd_parent[hyd_rb] = hyd_ra
            else:
                hyd_parent[hyd_ra] = hyd_rb

    for hyd_rule in sorted(hyd_rules, key=lambda r: r.hyd_rule_id):
        _, hyd_sn, _ = hyd_project_nfkc_offsets(hyd_rule.hyd_alias_src)
        _, hyd_cn, _ = hyd_project_nfkc_offsets(hyd_rule.hyd_canon_dst)
        hyd_sc, hyd_cc = hyd_sn.strip(), hyd_cn.strip()
        if hyd_sc and hyd_cc:
            hyd_unite(hyd_sc, hyd_cc)
            if hyd_rule.hyd_equiv_grp:
                hyd_unite(hyd_rule.hyd_equiv_grp.lower(), hyd_cc)

    hyd_buckets: Dict[str, List[str]] = {}
    for hyd_node in sorted(hyd_parent):
        hyd_buckets.setdefault(hyd_find(hyd_node), []).append(hyd_node)
    hyd_classes: Dict[str, Tuple[str, ...]] = {}
    for hyd_members in hyd_buckets.values():
        hyd_sorted_m = tuple(sorted(set(hyd_members)))
        hyd_classes[hyd_sorted_m[0]] = hyd_sorted_m
    return hyd_classes


def hyd_select_best_rules(hyd_rules: Sequence[SluiceGateTermRule], hyd_at: str) -> Dict[str, SluiceGateTermRule]:
    hyd_active: Dict[str, List[SluiceGateTermRule]] = {}
    for hyd_rule in hyd_rules:
        if hyd_rule.hyd_eff_start <= hyd_at < hyd_rule.hyd_eff_end:
            _, hyd_ns, _ = hyd_project_nfkc_offsets(hyd_rule.hyd_alias_src)
            hyd_key = hyd_ns.strip()
            if hyd_key:
                hyd_active.setdefault(hyd_key, []).append(hyd_rule)
    hyd_chosen: Dict[str, SluiceGateTermRule] = {}
    for hyd_key, hyd_cands in hyd_active.items():
        hyd_ranked = sorted(hyd_cands, key=lambda r: (-r.hyd_rule_prio, r.hyd_rule_id))
        hyd_chosen[hyd_key] = hyd_ranked[0]
    return hyd_chosen


def hyd_rewrite_with_spans(
    sluice_query: str,
    hyd_active_map: Dict[str, SluiceGateTermRule],
) -> Tuple[str, str, List[SluiceGateTokenSpan], List[str]]:
    hyd_cspans, hyd_norm_txt, _ = hyd_project_nfkc_offsets(sluice_query)
    hyd_tok_spans: List[SluiceGateTokenSpan] = []
    hyd_parts: List[str] = []
    hyd_exp: List[str] = []
    hyd_seen = set()

    for hyd_m in _HYD_TOKEN_RE.finditer(hyd_norm_txt):
        hyd_ns, hyd_ne = hyd_m.start(), hyd_m.end()
        if hyd_ns >= len(hyd_cspans) or hyd_ne - 1 >= len(hyd_cspans):
            continue
        hyd_os = hyd_cspans[hyd_ns][0]
        hyd_oe = hyd_cspans[hyd_ne - 1][1]
        hyd_surf = sluice_query[hyd_os:hyd_oe]
        hyd_tn = hyd_m.group(0)
        hyd_hit_rule = hyd_active_map.get(hyd_tn)
        if hyd_hit_rule is None:
            for hyd_sk in sorted(hyd_active_map, key=lambda k: (-len(k), k)):
                if hyd_sk in hyd_tn:
                    hyd_hit_rule = hyd_active_map[hyd_sk]
                    break
        if hyd_hit_rule is not None:
            _, hyd_cn, _ = hyd_project_nfkc_offsets(hyd_hit_rule.hyd_canon_dst)
            hyd_rw = hyd_cn.strip()
            hyd_rid = hyd_hit_rule.hyd_rule_id
        else:
            hyd_rw = hyd_tn
            hyd_rid = ""
        hyd_tok_spans.append(
            SluiceGateTokenSpan(
                hyd_surface=hyd_surf,
                hyd_normalized=hyd_tn,
                hyd_orig_start=hyd_os,
                hyd_orig_end=hyd_oe,
                hyd_rewritten=hyd_rw,
                hyd_rule_id=hyd_rid,
            )
        )
        hyd_parts.append(hyd_rw)
        for hyd_w in hyd_rw.split():
            if hyd_w and hyd_w not in hyd_seen:
                hyd_seen.add(hyd_w)
                hyd_exp.append(hyd_w)
        if hyd_tn and hyd_tn not in hyd_seen:
            hyd_seen.add(hyd_tn)
            hyd_exp.append(hyd_tn)

    return hyd_norm_txt, " ".join(hyd_parts), hyd_tok_spans, hyd_exp


def hyd_merge_dialog_context(hyd_cur_terms: List[str], hyd_history: List[str]) -> Tuple[str, ...]:
    hyd_extra: List[str] = []
    for hyd_hint in hyd_history[:2]:
        hyd_clean = hyd_hint.strip()
        if hyd_clean and hyd_clean not in hyd_cur_terms:
            hyd_extra.append(hyd_clean)
    return tuple(hyd_extra)

