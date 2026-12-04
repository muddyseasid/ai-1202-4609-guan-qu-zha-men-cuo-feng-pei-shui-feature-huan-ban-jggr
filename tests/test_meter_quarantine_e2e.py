"""M8 端到端集成测试：报警隔离、中断 503、恢复复用快照、复位冷却全链路（HTTP + 管道）。"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

from hydrogate.db_store import IrrigationLedger
from hydrogate.http_app import create_hyd_http_server
from hydrogate.pipeline import SluicePlanPipeline
from hydrogate.seed_loader import load_hyd_baseline_seed


class TestMeterQuarantineEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "hydrogate_m8_e2e.sqlite3"
        self.store = IrrigationLedger(self.db_path)
        load_hyd_baseline_seed(self.store.connection)
        self.pipe = SluicePlanPipeline(self.store)
        self.server = create_hyd_http_server("127.0.0.1", 0, self.pipe)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)
        self.store.close()
        self._tmp.cleanup()

    def _http(self, method: str, path: str, body: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return int(resp.status), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return int(err.code), json.loads(err.read().decode("utf-8"))

    def test_full_alarm_outage_recover_reset_lifecycle(self) -> None:
        query = {"text": "东干夜灌闸 错峰", "at": "2026-12-02T10:00:00Z", "zone": "东干渠",
                 "shift_demand_m3h": 300.0}

        # 1. 报警隔离 HYD-901
        st, alarm = self._http("POST", "/api/v1/meters/alarm",
                               {"sluice_id": "HYD-901", "at": "2026-12-02T09:00:00Z"})
        self.assertEqual(st, 200)
        self.assertEqual(alarm["meter_state"], "isolated")

        # 2. 隔离期读数经遥测接口被拒收且不落库
        before = self._http("GET", "/healthz")[1]["counts"]["telemetry_points"]
        st, ing = self._http("POST", "/api/v1/telemetry",
                             {"item_id": "HYD-901", "value": 9999.0, "unit": "m3/h",
                              "sampled_at": "2026-12-02T09:30:00Z",
                              "ingested_at": "2026-12-02T09:31:00Z",
                              "at": "2026-12-02T09:31:00Z"})
        self.assertEqual(st, 200)
        self.assertFalse(ing["persisted"])
        self.assertEqual(ing["quarantine"]["outcome"], "quarantined_rejected")
        after = self._http("GET", "/healthz")[1]["counts"]["telemetry_points"]
        self.assertEqual(before, after)

        # 3. 隔离下查询：HYD-901 被剔除，降级标称排序且容量标记未实测，冻结快照
        st, qr = self._http("POST", "/api/v1/sluices", query)
        self.assertEqual(st, 200)
        returned = {item["sluice_id"] for item in qr["sluice_plans"]}
        self.assertNotIn("HYD-901", returned)
        self.assertEqual(qr["ranking_mode"], "degraded")
        self.assertFalse(qr["feasibility"]["capacity_verified"])
        self.assertEqual(qr["feasibility"]["capacity_basis"], "nominal_unverified")
        self.assertTrue(bool(qr["degraded_snapshot"]["snapshot_id"]))
        snap_id = qr["degraded_snapshot"]["snapshot_id"]

        # 4. 服务中断 -> 查询返回 503
        st, _ = self._http("POST", "/api/v1/query-outage/begin",
                           {"at": "2026-12-02T10:05:00Z"})
        self.assertEqual(st, 200)
        st, blocked = self._http("POST", "/api/v1/sluices", query)
        self.assertEqual(st, 503)
        self.assertTrue(blocked["outage"])

        # 5. 恢复查询 -> 同世代同支渠复用冻结的降级排序快照
        st, _ = self._http("POST", "/api/v1/query-outage/recover",
                           {"at": "2026-12-02T10:30:00Z"})
        self.assertEqual(st, 200)
        st, qr2 = self._http("POST", "/api/v1/sluices", query)
        self.assertEqual(st, 200)
        self.assertEqual(qr2["degraded_snapshot"]["snapshot_id"], snap_id)
        self.assertEqual(qr2["ranking_mode"], "degraded")
        # 恢复后仍按隔离期间降级排序签发凭据；此刻尚无新遥测，回执与在线世代一致
        self.assertTrue(bool(qr2["receipt"]["receipt_id"]))
        receipt_id = qr2["receipt"]["receipt_id"]
        st, chk = self._http("GET", f"/api/v1/receipts/{receipt_id}")
        self.assertEqual(st, 200)
        self.assertTrue(chk["valid"])

        # 6. 流量计复位：报警前迟到数据拒收，新采样到账才恢复
        st, rst = self._http("POST", "/api/v1/meters/reset",
                             {"sluice_id": "HYD-901", "at": "2026-12-02T10:40:00Z"})
        self.assertEqual(st, 200)
        self.assertEqual(rst["meter_state"], "reset_pending")

        st, late = self._http("POST", "/api/v1/telemetry",
                              {"item_id": "HYD-901", "value": 777.0, "unit": "m3/h",
                               "sampled_at": "2026-12-02T08:00:00Z",
                               "ingested_at": "2026-12-02T10:45:00Z",
                               "at": "2026-12-02T10:45:00Z"})
        self.assertFalse(late["persisted"])
        self.assertEqual(late["quarantine"]["outcome"], "stale_pre_reset_rejected")

        st, fresh = self._http("POST", "/api/v1/telemetry",
                               {"item_id": "HYD-901", "value": 370.0, "unit": "m3/h",
                                "sampled_at": "2026-12-02T10:50:00Z",
                                "ingested_at": "2026-12-02T10:51:00Z",
                                "at": "2026-12-02T10:51:00Z"})
        self.assertTrue(fresh["persisted"])
        self.assertEqual(fresh["meter_state"]["meter_state"], "normal")

        # 7. 状态与快照可观测
        st, meters = self._http("GET", "/api/v1/meters")
        self.assertEqual(st, 200)
        self.assertTrue(any(m["sluice_id"] == "HYD-901" and m["meter_state"] == "normal"
                            for m in meters["meters"]))
        st, snaps = self._http(
            "GET",
            "/api/v1/degraded-snapshots?canal_branch=" + urllib.parse.quote("东干渠"),
        )
        self.assertEqual(st, 200)
        self.assertTrue(any(s["snapshot_id"] == snap_id for s in snaps["snapshots"]))

    def test_demand_unmet_returns_shortfall_over_http(self) -> None:
        self._http("POST", "/api/v1/meters/alarm",
                   {"sluice_id": "HYD-901", "at": "2026-12-02T09:00:00Z"})
        st, qr = self._http(
            "POST",
            "/api/v1/sluices",
            {"text": "东干夜灌闸 错峰", "at": "2026-12-02T10:00:00Z", "zone": "东干渠",
             "shift_demand_m3h": 100000.0},
        )
        self.assertEqual(st, 200)
        self.assertEqual(qr["outcome_code"], "HYD_SHIFT_DEMAND_UNMET")
        self.assertFalse(qr["feasibility"]["feasible"])
        self.assertGreater(qr["feasibility"]["shortfall_m3h"], 0.0)


if __name__ == "__main__":
    unittest.main()
