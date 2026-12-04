"""M3 水权配额与维修禁启单元测试（覆盖 TRAP-19 / TRAP-43）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hydrogate.db_store import IrrigationLedger
from hydrogate.seed_loader import load_hyd_baseline_seed
from hydrogate.sluice_catalog.service import SluiceGateCatalogService
from hydrogate.water_right_gate.service import SluiceGateRestrictionService


class TestSluiceGateRestriction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = IrrigationLedger(Path(self._tmp.name) / "hydrogate.sqlite3")
        load_hyd_baseline_seed(self.store.connection)
        self.cat = SluiceGateCatalogService(self.store.connection)
        self.svc = SluiceGateRestrictionService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_half_open_window_boundary(self) -> None:
        """TRAP-19: 左闭右开有效窗 [start, end) 在起点生效、终点精确释放。"""
        self.svc.set_hyd_restriction(
            {
                "item_id": "HYD-901",
                "reason": "HYD_WINDOW_TEST",
                "win_start": "2026-12-02T11:00:00Z",
                "win_end": "2026-12-02T12:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:50:00Z",
        )
        items = self.cat.list_hyd_items()
        vis_start = self.svc.evaluate_hyd_items(items, "2026-12-02T11:00:00Z", None)
        vis_end = self.svc.evaluate_hyd_items(items, "2026-12-02T12:00:00Z", None)
        self.assertNotIn("HYD-901", vis_start.hyd_visible_ids)
        self.assertIn("HYD-901", vis_end.hyd_visible_ids)

    def test_restriction_survives_catalog_restore(self) -> None:
        """TRAP-43: 独立禁售约束不随目录回滚至旧世代而复活已禁售项。"""
        valid_rows = [{'item_id': 'HYD-906', 'title': '东干渠错峰节水闸门 三号智能闸', 'zone': '东干渠', 'code': 'EG-03-V2', 'tags': ['东干渠错峰节水闸门', '轮灌', '错峰', '智能测流'], 'base_metric': 395.0, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self.cat.stage_hyd_batch("b-r1", valid_rows, "2026-12-02T11:00:00Z")
        self.cat.publish_hyd_batch("b-r1", 1, "2026-12-02T11:05:00Z")
        self.svc.set_hyd_restriction(
            {
                "item_id": "HYD-901",
                "reason": "HYD_PERSISTENT_HOLD",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:06:00Z",
        )
        self.cat.restore_hyd_generation(1, 2, "2026-12-02T11:07:00Z")
        vis = self.svc.evaluate_hyd_items(self.cat.list_hyd_items(), "2026-12-02T11:08:00Z", None)
        self.assertNotIn("HYD-901", vis.hyd_visible_ids)
        self.assertNotIn("HYD-904", vis.hyd_visible_ids)

    def test_set_restriction_increments_generation(self) -> None:
        g0 = self.svc.current_hyd_rest_gen()
        res = self.svc.set_hyd_restriction(
            {
                "item_id": "HYD-901",
                "reason": "HYD_TEMP_BLOCK",
                "win_start": "2026-02-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:00:00Z",
        )
        self.assertEqual(res["restriction_generation"], g0 + 1)

    def test_release_restriction_restores_visibility(self) -> None:
        self.svc.set_hyd_restriction(
            {
                "item_id": "HYD-904",
                "reason": "HYD_RELEASED",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": False,
            },
            "2026-12-02T10:00:00Z",
        )
        vis = self.svc.evaluate_hyd_items(self.cat.list_hyd_items(), "2026-12-02T10:10:00Z", None)
        self.assertIn("HYD-904", vis.hyd_visible_ids)

    def test_grant_expiry_and_revocation(self) -> None:
        self.svc.upsert_hyd_grant(
            {
                "user_id": "auditor-temp",
                "tenant": "default",
                "role": "reviewer",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "revoked": True,
            },
            "2026-12-02T10:00:00Z",
        )
        grant = self.svc.get_hyd_grant("auditor-temp")
        self.assertIsNotNone(grant)
        vis = self.svc.evaluate_hyd_items(self.cat.list_hyd_items(), "2026-12-02T10:05:00Z", "auditor-temp")
        self.assertTrue(vis.hyd_all_masked)
        self.assertEqual(len(vis.hyd_visible_ids), 0)

    def test_invalid_restriction_window_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.set_hyd_restriction(
                {
                    "item_id": "HYD-901",
                    "win_start": "2026-12-10T00:00:00Z",
                    "win_end": "2026-12-01T00:00:00Z",
                },
                "2026-12-02T10:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()
