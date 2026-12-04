"""M8 流量计报警隔离与降级排序单元测试。

覆盖业务规则：
- TRAP-60 报警即隔离：隔离读数拒收，且不参与任何候选的流量特征标准化；
- TRAP-61 隔离剔除候选：可开闸不足时显式判定无可行方案；
- TRAP-62 标称未实测：降级排序按标称流量并标记 nominal_unverified，当班需水容量校验；
- TRAP-63 中断冻结：服务中断拒绝新查询，恢复后沿用隔离期降级排序快照签发凭据；
- TRAP-64 复位冷却：报警前迟到数据不能恢复实测排序，须等复位后新采样到账。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hydrogate.db_store import IrrigationLedger
from hydrogate.seed_loader import load_hyd_baseline_seed
from hydrogate.sluice_catalog.service import SluiceGateCatalogService
from hydrogate.flow_feature_bridge.service import SluiceGateTelemetryService
from hydrogate.irrigation_scorer.service import SluiceGateRankerService
from hydrogate.meter_quarantine.contracts import (
    HYD_BASIS_MEASURED,
    HYD_BASIS_NOMINAL,
    HYD_METER_ISOLATED,
    HYD_METER_NORMAL,
    HYD_METER_RESET_PENDING,
    HYD_RANK_DEGRADED,
    HYD_RANK_MEASURED,
    HYD_READING_ACCEPTED,
    HYD_READING_QUARANTINED,
    HYD_READING_STALE_PRE_RESET,
)
from hydrogate.meter_quarantine.service import (
    SluiceGateMeterQuarantineService,
    SluiceGateQueryOutageError,
)
from hydrogate.meter_quarantine.quarantine_features import (
    hyd_build_flow_features,
    hyd_evaluate_shift_feasibility,
)


class TestMeterQuarantine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = IrrigationLedger(Path(self._tmp.name) / "hydrogate_m8.sqlite3")
        load_hyd_baseline_seed(self.store.connection)
        self.cat = SluiceGateCatalogService(self.store.connection)
        self.quarantine = SluiceGateMeterQuarantineService(self.store.connection)
        self.tel = SluiceGateTelemetryService(self.store.connection, self.quarantine)
        self.ranker = SluiceGateRankerService(self.store.connection, self.quarantine)
        self.items = self.cat.list_hyd_items()
        self.at = "2026-12-02T10:00:00Z"

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    # ------------------------------------------------------------------ TRAP-60

    def test_alarm_quarantines_reading_and_excludes_from_standardization(self) -> None:
        """TRAP-60: 报警后隔离读数拒收，且隔离闸口不参与任何候选的标准化均值/方差。"""
        # 先给三个候选都补齐合格实测读数，建立 measured 基线
        for sid, val in (("HYD-901", 365.0), ("HYD-902", 400.0), ("HYD-903", 300.0)):
            self.tel.ingest_hyd_point(
                {"item_id": sid, "value": val, "unit": "m3/h", "schema_ver": "v2",
                 "sampled_at": "2026-12-02T09:00:00Z", "ingested_at": "2026-12-02T09:05:00Z"},
                "2026-12-02T09:05:00Z",
            )
        candidate_ids = ["HYD-901", "HYD-902", "HYD-903"]

        readings_before = self.tel.list_hyd_points()
        feats_before, decisions_before, mode_before = hyd_build_flow_features(
            [g for g in self.items if g.sluice_id in candidate_ids],
            readings_before, self.quarantine, self.at,
        )
        self.assertEqual(mode_before, HYD_RANK_MEASURED)
        self.assertIn("HYD-902", feats_before)
        z_before_903 = feats_before["HYD-903"].hyd_zscore

        # HYD-902 流量计报警 -> 隔离
        meter = self.quarantine.raise_hyd_meter_alarm("HYD-902", self.at, "HYD_FLOW_METER_ALARM")
        self.assertEqual(meter.hyd_state, HYD_METER_ISOLATED)

        # 隔离期读数被接入闸门拒收，不落库
        gate = self.quarantine.gate_hyd_reading(
            "HYD-902", "2026-12-02T10:10:00Z", "2026-12-02T10:11:00Z", self.at
        )
        self.assertEqual(gate.hyd_outcome, HYD_READING_QUARANTINED)
        self.assertFalse(gate.hyd_persisted)

        ingest = self.tel.ingest_hyd_point(
            {"item_id": "HYD-902", "value": 99999.0, "unit": "m3/h", "schema_ver": "v2",
             "sampled_at": "2026-12-02T10:10:00Z", "ingested_at": "2026-12-02T10:11:00Z"},
            "2026-12-02T10:11:00Z",
        )
        self.assertFalse(ingest["persisted"])
        self.assertEqual(ingest["quarantine"]["outcome"], HYD_READING_QUARANTINED)
        # 遥测流水条数没有因拒收而增加
        readings_after = self.tel.list_hyd_points()
        self.assertEqual(len(readings_after), len(readings_before))

        # 隔离闸口被剔出特征，且其读数不参与其他候选标准化
        feats_after, decisions_after, mode_after = hyd_build_flow_features(
            [g for g in self.items if g.sluice_id in candidate_ids],
            readings_after, self.quarantine, self.at,
        )
        self.assertNotIn("HYD-902", feats_after)
        self.assertTrue(any(d.sluice_id == "HYD-902" for d in decisions_after))
        # 发生报警隔离后整组回退标称降级；HYD-903 特征值变为目录标称，标准化在剩余候选间重算
        self.assertEqual(mode_after, HYD_RANK_DEGRADED)
        self.assertEqual(feats_after["HYD-903"].hyd_basis, HYD_BASIS_NOMINAL)
        self.assertNotAlmostEqual(feats_after["HYD-903"].hyd_zscore, z_before_903)

        # bundle 层同样物理排除隔离读数
        bundle = self.tel.resolve_hyd_bundle(self.items, self.at)
        self.assertNotIn("HYD-902", bundle.hyd_signals)
        self.assertIn("HYD-902", bundle.hyd_quarantined_ids)

    def test_quarantined_gate_removed_from_candidates_no_feasible_plan(self) -> None:
        """TRAP-61: 支渠可开闸本来就少，剔掉报警闸口后可显式返回无可行方案。"""
        # 西支渠只有 HYD-905 一个闸口，报警隔离后该支渠无候选
        self.quarantine.raise_hyd_meter_alarm("HYD-905", self.at)
        readings = self.tel.list_hyd_points()
        plan = self.ranker.hyd_build_quarantine_plan(
            gate_units=self.items,
            hyd_readings=readings,
            hyd_at=self.at,
            hyd_demand_m3h=100.0,
            hyd_limit=5,
            hyd_candidate_ids=["HYD-905"],
        )
        self.assertEqual(plan.hyd_outcome_code, "HYD_NO_FEASIBLE_GATE_AFTER_QUARANTINE")
        self.assertEqual(len(plan.hyd_entries), 0)
        self.assertTrue(any(d.sluice_id == "HYD-905" for d in plan.hyd_quarantine_decisions))

    # ------------------------------------------------------------------ TRAP-62

    def test_degraded_ranking_uses_nominal_and_marks_unverified(self) -> None:
        """TRAP-62: 缺测/隔离导致降级时按标称流量排序，容量依据标记为未实测。"""
        # 隔离 HYD-901，其余候选缺实测 -> 整组降级标称
        self.quarantine.raise_hyd_meter_alarm("HYD-901", self.at)
        readings = self.tel.list_hyd_points()
        plan = self.ranker.hyd_build_quarantine_plan(
            gate_units=self.items,
            hyd_readings=readings,
            hyd_at=self.at,
            hyd_demand_m3h=500.0,
            hyd_limit=5,
            hyd_candidate_ids=["HYD-902", "HYD-903", "HYD-905"],
        )
        self.assertEqual(plan.hyd_ranking_mode, HYD_RANK_DEGRADED)
        self.assertIsNotNone(plan.hyd_feasibility)
        self.assertEqual(plan.hyd_feasibility.hyd_basis, HYD_BASIS_NOMINAL)
        self.assertFalse(plan.hyd_feasibility.hyd_verified)
        # 标称容量：432 + 288 + 310 = 1030 >= 500
        self.assertTrue(plan.hyd_feasibility.hyd_feasible)
        self.assertAlmostEqual(plan.hyd_feasibility.hyd_capacity_m3h, 1030.0, places=4)
        # 标称值大的排前面：HYD-902(432) > HYD-905(310) > HYD-903(288)
        self.assertEqual([e.sluice_id for e in plan.hyd_entries], ["HYD-902", "HYD-905", "HYD-903"])
        self.assertTrue(all(e.hyd_dec_reason == "HYD_DEGRADED_NOMINAL_UNVERIFIED" for e in plan.hyd_entries))

    def test_shift_demand_unmet_reports_shortfall(self) -> None:
        """标称流量撑不住当班需水时给出缺口，而不是静默签发。"""
        self.quarantine.raise_hyd_meter_alarm("HYD-901", self.at)
        plan = self.ranker.hyd_build_quarantine_plan(
            gate_units=self.items,
            hyd_readings=self.tel.list_hyd_points(),
            hyd_at=self.at,
            hyd_demand_m3h=5000.0,
            hyd_limit=5,
            hyd_candidate_ids=["HYD-903", "HYD-905"],
        )
        self.assertEqual(plan.hyd_outcome_code, "HYD_SHIFT_DEMAND_UNMET")
        self.assertFalse(plan.hyd_feasibility.hyd_feasible)
        # 288 + 310 = 598；缺口 5000 - 598
        self.assertAlmostEqual(plan.hyd_feasibility.hyd_shortfall_m3h, 4402.0, places=4)

    def test_measured_ranking_when_all_candidates_have_live_readings(self) -> None:
        """全部候选具备合格实测读数时走 measured 标准化，容量标记为已实测。"""
        for sid, val in (("HYD-902", 410.0), ("HYD-903", 295.0), ("HYD-905", 320.0)):
            self.tel.ingest_hyd_point(
                {"item_id": sid, "value": val, "unit": "m3/h", "schema_ver": "v2",
                 "sampled_at": "2026-12-02T09:30:00Z", "ingested_at": "2026-12-02T09:31:00Z"},
                "2026-12-02T09:31:00Z",
            )
        plan = self.ranker.hyd_build_quarantine_plan(
            gate_units=self.items,
            hyd_readings=self.tel.list_hyd_points(),
            hyd_at=self.at,
            hyd_demand_m3h=500.0,
            hyd_limit=5,
            hyd_candidate_ids=["HYD-902", "HYD-903", "HYD-905"],
        )
        self.assertEqual(plan.hyd_ranking_mode, HYD_RANK_MEASURED)
        self.assertEqual(plan.hyd_feasibility.hyd_basis, HYD_BASIS_MEASURED)
        self.assertTrue(plan.hyd_feasibility.hyd_verified)

    def test_feasibility_helper_basis_flags(self) -> None:
        from hydrogate.meter_quarantine.contracts import HydFlowFeature

        measured = [
            HydFlowFeature("A", 100.0, 0.5, HYD_BASIS_MEASURED, "telemetry_live"),
            HydFlowFeature("B", 200.0, -0.5, HYD_BASIS_MEASURED, "telemetry_live"),
        ]
        fb = hyd_evaluate_shift_feasibility(measured, 350.0)
        self.assertTrue(fb.hyd_verified)
        self.assertFalse(fb.hyd_feasible)
        self.assertAlmostEqual(fb.hyd_shortfall_m3h, 50.0, places=4)
        nominal = [HydFlowFeature("C", 300.0, 0.0, HYD_BASIS_NOMINAL, "catalog_fallback")]
        fn = hyd_evaluate_shift_feasibility(nominal, 250.0)
        self.assertFalse(fn.hyd_verified)
        self.assertTrue(fn.hyd_feasible)

    # ------------------------------------------------------------------ TRAP-64

    def test_reset_pending_rejects_late_pre_reset_data_and_awaits_fresh_sample(self) -> None:
        """TRAP-64: 复位后报警前采下的迟到数据拒收，不能恢复实测排序。"""
        self.quarantine.raise_hyd_meter_alarm("HYD-902", "2026-12-02T09:00:00Z", min_samples=1)
        reset_state = self.quarantine.reset_hyd_meter("HYD-902", "2026-12-02T09:30:00Z")
        self.assertEqual(reset_state.hyd_state, HYD_METER_RESET_PENDING)

        # 报警前采样、复位后才到达的迟到数据 -> 拒收
        late_gate = self.quarantine.gate_hyd_reading(
            "HYD-902", "2026-12-02T08:50:00Z", "2026-12-02T09:35:00Z", "2026-12-02T09:35:00Z"
        )
        self.assertEqual(late_gate.hyd_outcome, HYD_READING_STALE_PRE_RESET)
        self.assertFalse(late_gate.hyd_persisted)

        late_ingest = self.tel.ingest_hyd_point(
            {"item_id": "HYD-902", "value": 8888.0, "unit": "m3/h", "schema_ver": "v2",
             "sampled_at": "2026-12-02T08:50:00Z", "ingested_at": "2026-12-02T09:35:00Z"},
            "2026-12-02T09:35:00Z",
        )
        self.assertFalse(late_ingest["persisted"])
        # 迟到数据没有恢复实测资格
        still_pending = self.quarantine.get_hyd_meter_state("HYD-902")
        self.assertEqual(still_pending.hyd_state, HYD_METER_RESET_PENDING)

        # 复位后新采样（采样时刻严格晚于复位时刻）到账 -> 恢复 normal 实测资格
        fresh = self.tel.ingest_hyd_point(
            {"item_id": "HYD-902", "value": 420.0, "unit": "m3/h", "schema_ver": "v2",
             "sampled_at": "2026-12-02T09:40:00Z", "ingested_at": "2026-12-02T09:41:00Z"},
            "2026-12-02T09:41:00Z",
        )
        self.assertTrue(fresh["persisted"])
        self.assertEqual(fresh["quarantine"]["outcome"], HYD_READING_ACCEPTED)
        recovered = self.quarantine.get_hyd_meter_state("HYD-902")
        self.assertEqual(recovered.hyd_state, HYD_METER_NORMAL)
        self.assertGreaterEqual(recovered.hyd_post_reset_samples, 1)

    def test_reset_requires_configured_sample_count(self) -> None:
        """min_samples>1 时需多条复位后新采样才恢复实测排序。"""
        self.quarantine.raise_hyd_meter_alarm(
            "HYD-903", "2026-12-02T09:00:00Z", min_samples=2
        )
        self.quarantine.reset_hyd_meter("HYD-903", "2026-12-02T09:30:00Z")
        self.tel.ingest_hyd_point(
            {"item_id": "HYD-903", "value": 290.0, "unit": "m3/h", "schema_ver": "v2",
             "sampled_at": "2026-12-02T09:40:00Z", "ingested_at": "2026-12-02T09:41:00Z"},
            "2026-12-02T09:41:00Z",
        )
        self.assertEqual(self.quarantine.get_hyd_meter_state("HYD-903").hyd_state, HYD_METER_RESET_PENDING)
        self.tel.ingest_hyd_point(
            {"item_id": "HYD-903", "value": 292.0, "unit": "m3/h", "schema_ver": "v2",
             "sampled_at": "2026-12-02T09:50:00Z", "ingested_at": "2026-12-02T09:51:00Z"},
            "2026-12-02T09:51:00Z",
        )
        self.assertEqual(self.quarantine.get_hyd_meter_state("HYD-903").hyd_state, HYD_METER_NORMAL)

    # ------------------------------------------------------------------ TRAP-63

    def test_outage_blocks_query_and_recover_reuses_frozen_snapshot(self) -> None:
        """TRAP-63: 中断拒绝新查询；恢复后同世代同支渠复用隔离期冻结的降级快照。"""
        # 隔离 HYD-901 制造降级，并在“隔离期间”冻结一份降级快照
        self.quarantine.raise_hyd_meter_alarm("HYD-901", "2026-12-02T09:00:00Z")
        editions = {"lexicon": 1, "catalog": 1, "restriction": 2, "telemetry": 1}
        snap1 = self.quarantine.save_hyd_degraded_snapshot(
            canal_branch="东干渠",
            hyd_at="2026-12-02T09:10:00Z",
            hyd_ranking_mode=HYD_RANK_DEGRADED,
            hyd_ranked_ids=["HYD-902"],
            hyd_editions=editions,
            hyd_isolated_ids=["HYD-901"],
            hyd_reason="meter_quarantine_degraded_ranking",
        )

        # 服务中断
        self.quarantine.begin_hyd_outage("2026-12-02T09:20:00Z")
        with self.assertRaises(SluiceGateQueryOutageError):
            self.quarantine.ensure_hyd_query_available()

        # 恢复查询
        self.quarantine.recover_hyd_outage("2026-12-02T09:50:00Z")
        self.quarantine.ensure_hyd_query_available()  # 不再抛错

        # 恢复后仍按隔离期间的降级排序快照签发（同世代同支渠命中同一份）
        snap2 = self.quarantine.latest_hyd_degraded_snapshot("东干渠", editions)
        self.assertIsNotNone(snap2)
        self.assertEqual(snap2.hyd_snapshot_id, snap1.hyd_snapshot_id)
        self.assertEqual(snap2.hyd_ranked_ids, ("HYD-902",))
        self.assertEqual(snap2.hyd_ranking_mode, HYD_RANK_DEGRADED)

        # 世代漂移后不得误用旧快照
        drifted = dict(editions, telemetry=9)
        self.assertIsNone(self.quarantine.latest_hyd_degraded_snapshot("东干渠", drifted))

    def test_snapshot_persists_across_reopen(self) -> None:
        """冻结快照与隔离状态落库，重开连接后可完整回读。"""
        self.quarantine.raise_hyd_meter_alarm("HYD-905", "2026-12-02T09:00:00Z")
        snap = self.quarantine.save_hyd_degraded_snapshot(
            canal_branch="西支渠",
            hyd_at="2026-12-02T09:10:00Z",
            hyd_ranking_mode=HYD_RANK_DEGRADED,
            hyd_ranked_ids=["HYD-905"],
            hyd_editions={"lexicon": 1, "catalog": 1, "restriction": 2, "telemetry": 1},
            hyd_isolated_ids=["HYD-905"],
            hyd_reason="meter_quarantine_degraded_ranking",
        )
        db_path = self.store.hyd_db_path
        self.store.close()
        reopened = IrrigationLedger(db_path)
        try:
            q2 = SluiceGateMeterQuarantineService(reopened.connection)
            loaded = q2.load_hyd_degraded_snapshot(snap.hyd_snapshot_id)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.hyd_ranked_ids, ("HYD-905",))
            self.assertEqual(q2.get_hyd_meter_state("HYD-905").hyd_state, HYD_METER_ISOLATED)
        finally:
            reopened.close()


if __name__ == "__main__":
    unittest.main()
