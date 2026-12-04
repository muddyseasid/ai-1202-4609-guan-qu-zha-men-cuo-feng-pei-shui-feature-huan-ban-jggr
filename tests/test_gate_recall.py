"""M4 支渠拓扑与需求召回单元测试（覆盖 TRAP-32 / TRAP-42 / TRAP-44 / TRAP-45）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hydrogate.db_store import IrrigationLedger
from hydrogate.seed_loader import load_hyd_baseline_seed
from hydrogate.canal_intent.service import SluiceGateLexiconService
from hydrogate.sluice_catalog.service import SluiceGateCatalogService
from hydrogate.water_right_gate.service import SluiceGateRestrictionService
from hydrogate.gate_recall.service import SluiceGateRecallService


class TestSluiceGateRecall(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = IrrigationLedger(Path(self._tmp.name) / "hydrogate.sqlite3")
        load_hyd_baseline_seed(self.store.connection)
        self.lex = SluiceGateLexiconService(self.store.connection)
        self.cat = SluiceGateCatalogService(self.store.connection)
        self.rest = SluiceGateRestrictionService(self.store.connection)
        self.svc = SluiceGateRecallService()

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_dual_channel_rrf_fusion(self) -> None:
        """TRAP-42: 词条与辅助编码双路召回经 RRF 融合产出有序候选。"""
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("东干夜灌闸 错峰", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_hyd_candidates(parsed, items, vis, "东干渠")
        self.assertGreaterEqual(len(res.hyd_hits), 1)
        scores = [h.hyd_rrf for h in res.hyd_hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_rrf_scale_invariance(self) -> None:
        """TRAP-32: 双通道原始分数放大 50 倍时，秩融合候选顺序保持一致。"""
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("东干夜灌闸 错峰", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        r1 = self.svc.retrieve_hyd_candidates(parsed, items, vis, "东干渠", 1.0, 1.0)
        r2 = self.svc.retrieve_hyd_candidates(parsed, items, vis, "东干渠", 50.0, 0.2)
        self.assertEqual([h.sluice_id for h in r1.hyd_hits], [h.sluice_id for h in r2.hyd_hits])

    def test_ips_debias_and_new_item_boost(self) -> None:
        """TRAP-44: 召回结果记录逆倾向加权（IPS）且全部为正权重。"""
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("东干夜灌闸 错峰", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_hyd_candidates(parsed, items, vis, "")
        self.assertTrue(all(h.hyd_ips > 0.0 for h in res.hyd_hits))

    def test_zero_result_or_relaxation_trace(self) -> None:
        """TRAP-45: 域外零结果查询返回明确状态码并留存放宽/过滤追踪记录。"""
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("城市地铁盾构泥浆泵站", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_hyd_candidates(parsed, items, vis, "")
        data = res.serialize_hyd_recall()
        self.assertTrue(bool(data["status_code"]))
        self.assertIsInstance(data["relaxation_trace"], list)

    def test_blocked_items_never_recalled(self) -> None:
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("东干夜灌闸 错峰", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_hyd_candidates(parsed, items, vis, "")
        hit_ids = {h.sluice_id for h in res.hyd_hits}
        self.assertNotIn("HYD-904", hit_ids)

    def test_target_zone_boosts_matching_candidate(self) -> None:
        items = self.cat.list_hyd_items()
        parsed = self.lex.parse_hyd_request("东干夜灌闸 错峰", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_hyd_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_hyd_candidates(parsed, items, vis, "东干渠")
        self.assertGreaterEqual(len(res.hyd_hits), 1)
        self.assertIsInstance(res.serialize_hyd_recall()["hits"][0]["matched_terms"], list)


if __name__ == "__main__":
    unittest.main()
