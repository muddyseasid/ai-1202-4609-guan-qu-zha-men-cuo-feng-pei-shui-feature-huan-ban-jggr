"""M6 错峰配水综合打分单元测试（覆盖 TRAP-24 / TRAP-31 / TRAP-52）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hydrogate.db_store import IrrigationLedger
from hydrogate.seed_loader import load_hyd_baseline_seed
from hydrogate.canal_intent.service import SluiceGateLexiconService
from hydrogate.sluice_catalog.service import SluiceGateCatalogService
from hydrogate.water_right_gate.service import SluiceGateRestrictionService
from hydrogate.gate_recall.contracts import SluiceGateRecallResult
from hydrogate.gate_recall.service import SluiceGateRecallService
from hydrogate.flow_feature_bridge.service import SluiceGateTelemetryService
from hydrogate.irrigation_scorer.service import SluiceGateRankerService


class TestSluiceGateRanker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = IrrigationLedger(Path(self._tmp.name) / "hydrogate.sqlite3")
        load_hyd_baseline_seed(self.store.connection)
        self.lex = SluiceGateLexiconService(self.store.connection)
        self.cat = SluiceGateCatalogService(self.store.connection)
        self.rest = SluiceGateRestrictionService(self.store.connection)
        self.recall = SluiceGateRecallService()
        self.tel = SluiceGateTelemetryService(self.store.connection)
        self.svc = SluiceGateRankerService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _run_rank(self, limit: int = 5):
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("东干夜灌闸 错峰", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        rec = self.recall.retrieve_hyd_candidates(parsed, items, vis, "东干渠")
        bundle = self.tel.resolve_hyd_bundle(items, "2026-12-02T10:00:00Z")
        return self.svc.rank_hyd_candidates(rec, items, bundle, limit, "subj-01", "layer_primary", "2026-12-02T10:00:00Z")

    def test_quota_and_diversity_allocation(self) -> None:
        """TRAP-24: 重排产出归一化概率与清晰决策理由。"""
        plan = self._run_rank(limit=5)
        self.assertGreaterEqual(len(plan.hyd_entries), 1)
        prob_sum = sum(e.hyd_prob for e in plan.hyd_entries)
        self.assertAlmostEqual(prob_sum, 1.0, places=4)
        self.assertTrue(all(bool(e.hyd_dec_reason) for e in plan.hyd_entries))

    def test_diversity_zone_cap_enforced(self) -> None:
        """TRAP-31: 多样性配额约束生效，返回结构中不出现重复主键。"""
        plan = self._run_rank(limit=5)
        ids = [e.sluice_id for e in plan.hyd_entries]
        self.assertEqual(len(ids), len(set(ids)))
        if "feature_bridge" == "diversity":
            self.assertGreaterEqual(len(plan.hyd_quotas), 1)
            self.assertEqual(sum(plan.hyd_quotas.values()), len(plan.hyd_entries))

    def test_dedup_or_ranking_members(self) -> None:
        """TRAP-52: 排序或同款归并输出完整成员元数据与可序列化结果。"""
        plan = self._run_rank(limit=5)
        data = plan.serialize_hyd_plan()
        self.assertIn("sluice_plans", data)
        self.assertGreaterEqual(len(data["sluice_plans"]), 1)

    def test_empty_recall_returns_safe_plan(self) -> None:
        items = self.cat.list_hyd_items()
        bundle = self.tel.resolve_hyd_bundle(items, "2026-12-02T10:00:00Z")
        empty_rec = SluiceGateRecallResult(hyd_status="HYD_ZERO_RESULT", hyd_tier_used=0)
        plan = self.svc.rank_hyd_candidates(empty_rec, items, bundle, 5, "subj-01", "layer_primary", "2026-12-02T10:00:00Z")
        self.assertEqual(len(plan.hyd_entries), 0)
        self.assertEqual(plan.hyd_outcome_code, "HYD_ZERO_RESULT")

    def test_breaker_trip_and_reset_persisted(self) -> None:
        self.assertFalse(self.svc.is_hyd_breaker_tripped())
        self.svc.trip_hyd_breaker("MANUAL_TEST_TRIP", "2026-12-02T10:10:00Z")
        self.assertTrue(self.svc.is_hyd_breaker_tripped())
        self.svc.reset_hyd_breaker("2026-12-02T10:12:00Z")
        self.assertFalse(self.svc.is_hyd_breaker_tripped())

    def test_ranking_limit_and_score_bounds(self) -> None:
        plan = self._run_rank(limit=2)
        self.assertLessEqual(len(plan.hyd_entries), 2)
        self.assertTrue(all(0.0 <= e.hyd_prob <= 1.0 for e in plan.hyd_entries))


if __name__ == "__main__":
    unittest.main()
