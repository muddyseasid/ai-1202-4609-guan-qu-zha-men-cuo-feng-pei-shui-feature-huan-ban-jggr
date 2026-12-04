"""M2 闸门台账版本签发单元测试（覆盖 TRAP-05 / TRAP-23）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hydrogate.db_store import IrrigationLedger
from hydrogate.seed_loader import load_hyd_baseline_seed
from hydrogate.sluice_catalog.service import SluiceGateCatalogConflictError, SluiceGateCatalogService


class TestSluiceGateCatalog(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = IrrigationLedger(Path(self._tmp.name) / "hydrogate.sqlite3")
        load_hyd_baseline_seed(self.store.connection)
        self.svc = SluiceGateCatalogService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_stage_isolates_dirty_rows(self) -> None:
        """TRAP-05: 暂存批次自动隔离缺编号或非法坏行，同时保留合法行且不改在线目录。"""
        before_ids = {it.sluice_id for it in self.svc.list_hyd_items()}
        rows = [{'item_id': 'HYD-906', 'title': '东干渠错峰节水闸门 三号智能闸', 'zone': '东干渠', 'code': 'EG-03-V2', 'tags': ['东干渠错峰节水闸门', '轮灌', '错峰', '智能测流'], 'base_metric': 395.0, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}, {'item_id': 'HYD-BAD', 'title': '负流量坏闸口', 'zone': '东干渠', 'code': '', 'tags': [], 'base_metric': -80.0, 'base_score': 0.4}]
        summary = self.svc.stage_hyd_batch("batch-dirty-01", rows, "2026-12-02T11:00:00Z")
        self.assertEqual(summary.hyd_accepted_n, 1)
        self.assertEqual(len(summary.hyd_rejected_rows), 1)
        after_ids = {it.sluice_id for it in self.svc.list_hyd_items()}
        self.assertEqual(before_ids, after_ids)

    def test_optimistic_lock_and_monotonic_restore(self) -> None:
        """TRAP-23: 发布与回滚强制校验预期世代，回滚后目录世代继续单调递增。"""
        valid_rows = [{'item_id': 'HYD-906', 'title': '东干渠错峰节水闸门 三号智能闸', 'zone': '东干渠', 'code': 'EG-03-V2', 'tags': ['东干渠错峰节水闸门', '轮灌', '错峰', '智能测流'], 'base_metric': 395.0, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self.svc.stage_hyd_batch("batch-v2", valid_rows, "2026-12-02T11:00:00Z")
        with self.assertRaises(SluiceGateCatalogConflictError):
            self.svc.publish_hyd_batch("batch-v2", expected_gen := 99, "2026-12-02T11:01:00Z")
        pub = self.svc.publish_hyd_batch("batch-v2", 1, "2026-12-02T11:02:00Z")
        self.assertEqual(pub.hyd_generation, 2)
        with self.assertRaises(SluiceGateCatalogConflictError):
            self.svc.restore_hyd_generation(1, 1, "2026-12-02T11:03:00Z")
        rest = self.svc.restore_hyd_generation(1, 2, "2026-12-02T11:04:00Z")
        self.assertEqual(rest.hyd_generation, 3)
        self.assertEqual(self.svc.current_hyd_cat_gen(), 3)

    def test_publish_updates_active_catalog_and_snapshot(self) -> None:
        valid_rows = [{'item_id': 'HYD-906', 'title': '东干渠错峰节水闸门 三号智能闸', 'zone': '东干渠', 'code': 'EG-03-V2', 'tags': ['东干渠错峰节水闸门', '轮灌', '错峰', '智能测流'], 'base_metric': 395.0, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        new_id = valid_rows[0]["item_id"]
        self.svc.stage_hyd_batch("batch-live", valid_rows, "2026-12-02T11:00:00Z")
        ed = self.svc.publish_hyd_batch("batch-live", 1, "2026-12-02T11:05:00Z")
        self.assertEqual(ed.hyd_generation, 2)
        ids = {it.sluice_id for it in self.svc.list_hyd_items()}
        self.assertIn(new_id, ids)

    def test_publish_empty_batch_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.publish_hyd_batch("non-existent-batch", 1, "2026-12-02T11:05:00Z")

    def test_restore_missing_generation_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.restore_hyd_generation(999, 1, "2026-12-02T11:05:00Z")

    def test_stage_empty_batch_id_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.stage_hyd_batch("   ", [], "2026-12-02T11:05:00Z")


if __name__ == "__main__":
    unittest.main()
