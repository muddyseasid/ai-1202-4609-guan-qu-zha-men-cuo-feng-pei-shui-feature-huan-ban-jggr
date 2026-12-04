from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class SluiceGateTermRule:
    hyd_rule_id: str
    hyd_alias_src: str
    hyd_canon_dst: str
    hyd_rule_prio: int
    hyd_equiv_grp: str
    hyd_eff_start: str
    hyd_eff_end: str

    def serialize_hyd_rule(self) -> Dict[str, Any]:
        return {
            "rule_id": self.hyd_rule_id,
            "source_phrase": self.hyd_alias_src,
            "canonical_phrase": self.hyd_canon_dst,
            "priority": self.hyd_rule_prio,
            "equiv_group": self.hyd_equiv_grp,
            "eff_start": self.hyd_eff_start,
            "eff_end": self.hyd_eff_end,
        }


@dataclass(frozen=True)
class SluiceGateTokenSpan:
    hyd_surface: str
    hyd_normalized: str
    hyd_orig_start: int
    hyd_orig_end: int
    hyd_rewritten: str
    hyd_rule_id: str = ""

    def serialize_hyd_span(self) -> Dict[str, Any]:
        return {
            "surface": self.hyd_surface,
            "normalized": self.hyd_normalized,
            "orig_start": self.hyd_orig_start,
            "orig_end": self.hyd_orig_end,
            "rewritten": self.hyd_rewritten,
            "rule_id": self.hyd_rule_id,
        }


@dataclass(frozen=True)
class SluiceGateOverlapWarning:
    hyd_alias_src: str
    hyd_first_rule: str
    hyd_second_rule: str
    hyd_ov_start: str
    hyd_ov_end: str

    def serialize_hyd_overlap(self) -> Dict[str, Any]:
        return {
            "source_phrase": self.hyd_alias_src,
            "first_rule_id": self.hyd_first_rule,
            "second_rule_id": self.hyd_second_rule,
            "overlap_start": self.hyd_ov_start,
            "overlap_end": self.hyd_ov_end,
        }


@dataclass(frozen=True)
class SluiceGateParsedQuery:
    sluice_query: str
    hyd_norm_query: str
    hyd_rewritten_query: str
    hyd_lex_gen: int
    hyd_spans: Tuple[SluiceGateTokenSpan, ...] = field(default_factory=tuple)
    hyd_terms: Tuple[str, ...] = field(default_factory=tuple)
    hyd_equiv_map: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    hyd_overlaps: Tuple[SluiceGateOverlapWarning, ...] = field(default_factory=tuple)
    hyd_carryover: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_hyd_query(self) -> Dict[str, Any]:
        return {
            "raw_text": self.sluice_query,
            "normalized_text": self.hyd_norm_query,
            "rewritten_text": self.hyd_rewritten_query,
            "lexicon_generation": self.hyd_lex_gen,
            "spans": [sp.serialize_hyd_span() for sp in self.hyd_spans],
            "expanded_terms": list(self.hyd_terms),
            "equivalence_classes": {k: list(v) for k, v in self.hyd_equiv_map.items()},
            "overlaps": [ow.serialize_hyd_overlap() for ow in self.hyd_overlaps],
            "context_carryover": list(self.hyd_carryover),
        }
