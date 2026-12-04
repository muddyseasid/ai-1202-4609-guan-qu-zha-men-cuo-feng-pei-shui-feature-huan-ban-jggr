import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from hydrogate.canal_intent.contracts import SluiceGateParsedQuery, SluiceGateTermRule
from hydrogate.canal_intent.sluice_vocab import (
    hyd_build_equivalence_classes,
    hyd_detect_rule_overlaps,
    hyd_merge_dialog_context,
    hyd_rewrite_with_spans,
    hyd_select_best_rules,
)


class SluiceGateLexiconService:
    def __init__(self, hyd_conn: sqlite3.Connection) -> None:
        self._hyd_conn = hyd_conn

    def current_hyd_lex_gen(self) -> int:
        hyd_row = self._hyd_conn.execute(
            "SELECT hyd_generation FROM hyd_edition_ledger WHERE hyd_domain_slot = ?",
            ("lexicon",),
        ).fetchone()
        return int(hyd_row[0]) if hyd_row else 1

    def list_hyd_rules(self) -> List[SluiceGateTermRule]:
        hyd_rows = self._hyd_conn.execute(
            "SELECT hyd_rule_id, hyd_alias_src, hyd_canon_dst, hyd_rule_prio, hyd_equiv_grp, hyd_eff_start, hyd_eff_end "
            "FROM hyd_lexicon_rules ORDER BY hyd_rule_prio DESC, hyd_rule_id ASC"
        ).fetchall()
        return [
            SluiceGateTermRule(
                hyd_rule_id=r[0],
                hyd_alias_src=r[1],
                hyd_canon_dst=r[2],
                hyd_rule_prio=int(r[3]),
                hyd_equiv_grp=r[4],
                hyd_eff_start=r[5],
                hyd_eff_end=r[6],
            )
            for r in hyd_rows
        ]

    def upsert_hyd_rule(self, hyd_payload: Dict[str, Any], hyd_at: str) -> Dict[str, Any]:
        hyd_rid = str(hyd_payload.get("rule_id", "")).strip()
        hyd_src = str(hyd_payload.get("source", hyd_payload.get("source_phrase", ""))).strip()
        hyd_dst = str(hyd_payload.get("canonical", hyd_payload.get("canonical_phrase", ""))).strip()
        if not hyd_rid or not hyd_src or not hyd_dst:
            raise ValueError("HYD_INVALID_LEXICON_RULE")
        hyd_prio = int(hyd_payload.get("priority", 10))
        hyd_grp = str(hyd_payload.get("equiv_group", "")).strip()
        hyd_es = str(hyd_payload.get("eff_start", "2026-01-01T00:00:00Z")).strip()
        hyd_ee = str(hyd_payload.get("eff_end", "2027-01-01T00:00:00Z")).strip()
        if hyd_ee <= hyd_es:
            raise ValueError("HYD_INVALID_EFFECTIVE_WINDOW")
        with self._hyd_conn:
            self._hyd_conn.execute(
                "INSERT INTO hyd_lexicon_rules "
                "(hyd_rule_id, hyd_alias_src, hyd_canon_dst, hyd_rule_prio, hyd_equiv_grp, hyd_eff_start, hyd_eff_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(hyd_rule_id) DO UPDATE SET "
                "hyd_alias_src=excluded.hyd_alias_src, hyd_canon_dst=excluded.hyd_canon_dst, "
                "hyd_rule_prio=excluded.hyd_rule_prio, hyd_equiv_grp=excluded.hyd_equiv_grp, "
                "hyd_eff_start=excluded.hyd_eff_start, hyd_eff_end=excluded.hyd_eff_end",
                (hyd_rid, hyd_src, hyd_dst, hyd_prio, hyd_grp, hyd_es, hyd_ee),
            )
            self._hyd_conn.execute(
                "UPDATE hyd_edition_ledger SET hyd_generation = hyd_generation + 1, hyd_updated_at = ? WHERE hyd_domain_slot = ?",
                (hyd_at, "lexicon"),
            )
        hyd_gen = self.current_hyd_lex_gen()
        hyd_ovs = hyd_detect_rule_overlaps(self.list_hyd_rules())
        return {
            "rule_id": hyd_rid,
            "lexicon_generation": hyd_gen,
            "overlap_count": len(hyd_ovs),
            "overlaps": [o.serialize_hyd_overlap() for o in hyd_ovs],
        }

    def parse_hyd_request(
        self,
        sluice_query: str,
        hyd_at: str,
        hyd_history: Optional[Sequence[str]] = None,
    ) -> SluiceGateParsedQuery:
        hyd_rules = self.list_hyd_rules()
        hyd_amap = hyd_select_best_rules(hyd_rules, hyd_at)
        hyd_ntxt, hyd_rtxt, hyd_sp, hyd_exp = hyd_rewrite_with_spans(sluice_query, hyd_amap)
        hyd_carry = hyd_merge_dialog_context(hyd_exp, list(hyd_history or ()))
        for hyd_ct in hyd_carry:
            if hyd_ct not in hyd_exp:
                hyd_exp.append(hyd_ct)
        hyd_eq = hyd_build_equivalence_classes(hyd_rules)
        hyd_ovs = hyd_detect_rule_overlaps(hyd_rules)
        return SluiceGateParsedQuery(
            sluice_query=sluice_query,
            hyd_norm_query=hyd_ntxt,
            hyd_rewritten_query=hyd_rtxt,
            hyd_lex_gen=self.current_hyd_lex_gen(),
            hyd_spans=tuple(hyd_sp),
            hyd_terms=tuple(hyd_exp),
            hyd_equiv_map=hyd_eq,
            hyd_overlaps=tuple(hyd_ovs),
            hyd_carryover=hyd_carry,
        )
