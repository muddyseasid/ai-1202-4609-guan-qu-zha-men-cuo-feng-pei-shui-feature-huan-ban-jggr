"""灌区闸门错峰配水特征换版结构化命令行接口（供本地调试与终端演示）。"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from hydrogate.db_store import IrrigationLedger, resolve_hyd_db_path
from hydrogate.http_app import create_hyd_http_server
from hydrogate.pipeline import (
    SluiceGatePipelineConflictError,
    SluiceGatePipelineQueryOutageError,
    SluiceGatePipelineStaleReceiptError,
    SluicePlanPipeline,
)
from hydrogate.seed_loader import load_hyd_baseline_seed, load_hyd_dirty_bundle


def _print_hyd_json(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _open_hyd_runtime(db_arg: Optional[str], auto_seed: bool = True) -> tuple[IrrigationLedger, SluicePlanPipeline]:
    db_path = resolve_hyd_db_path(db_arg)
    store = IrrigationLedger(db_path)
    if auto_seed:
        load_hyd_baseline_seed(store.connection, force=False)
    return store, SluicePlanPipeline(store)


def build_hyd_parser() -> argparse.ArgumentParser:
    """构建灌区闸门错峰配水特征换版子命令解析器。"""
    parser = argparse.ArgumentParser(
        prog="hydrogate",
        description="灌区闸门错峰配水特征换版 — 面向灌区水情调度工程师的纯标准库后端工具",
    )
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认读取 HYDROGATE_DB_PATH）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-db", help="初始化 SQLite WAL 表结构并装载基线样例数据")
    p_init.add_argument("--force", action="store_true", help="强制清空后重新装载基线数据")
    p_init.add_argument("--seed", default=None, help="自定义基线种子 JSON 路径")

    sub.add_parser("status", help="输出服务台账统计、四维世代与熔断开关状态")

    p_serve = sub.add_parser("serve", help="启动 ThreadingHTTPServer 在线接口服务")
    p_serve.add_argument("--host", default="0.0.0.0", help="监听主机地址")
    p_serve.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("HYDROGATE_PORT", str(18248))),
        help="监听端口（默认 18248）",
    )

    p_query = sub.add_parser("plan-sluices", help="执行一次在线灌区闸门错峰配水特征换版并签发回执")
    p_query.add_argument("--query", required=True, help="待处理业务查询文本")
    p_query.add_argument("--at", default="2026-12-02T10:00:00Z", help="评估时间戳（ISO-8601 UTC）")
    p_query.add_argument("--zone", default="", help="目标业务分区（canal_branch）")
    p_query.add_argument("--limit", type=int, default=5, help="最大返回条数")
    p_query.add_argument("--user-id", default=None, help="访问授权用户标识")
    p_query.add_argument("--subject-id", default="", help="实验分流主体标识")
    p_query.add_argument("--layer", default="", help="互斥实验层名")
    p_query.add_argument("--history", action="append", default=[], help="多轮会话历史上下文（可多次传入）")
    p_query.add_argument("--export-receipt", default=None, help="原子导出回执 JSON 文件路径")
    p_query.add_argument("--shift-demand", type=float, default=0.0, help="当班需水量（m3/h），用于标称/实测容量可行性校验")

    p_malm = sub.add_parser("meter-alarm", help="流量计报警并立即隔离该闸口，隔离读数拒收")
    p_malm.add_argument("--sluice-id", required=True, help="报警闸口编号")
    p_malm.add_argument("--reason", default="HYD_FLOW_METER_ALARM", help="报警原因码")
    p_malm.add_argument("--at", default="2026-12-02T10:00:00Z", help="报警时间戳")
    p_malm.add_argument("--min-samples", type=int, default=1, help="复位后恢复实测排序所需新采样数")

    p_mrst = sub.add_parser("meter-reset", help="流量计复位进入冷却，报警前迟到数据拒收，等待新采样")
    p_mrst.add_argument("--sluice-id", required=True, help="复位闸口编号")
    p_mrst.add_argument("--at", default="2026-12-02T10:30:00Z", help="复位时间戳")

    sub.add_parser("meter-status", help="查看全部流量计隔离生命周期状态")

    p_ob = sub.add_parser("outage-begin", help="置查询服务中断标志，中断期间拒绝新查询")
    p_ob.add_argument("--reason", default="HYD_QUERY_SERVICE_OUTAGE", help="中断原因码")
    p_ob.add_argument("--at", default="2026-12-02T10:40:00Z", help="中断时间戳")

    p_or = sub.add_parser("outage-recover", help="恢复查询服务，沿用隔离期冻结的降级排序签发凭据")
    p_or.add_argument("--at", default="2026-12-02T11:00:00Z", help="恢复时间戳")

    p_snap = sub.add_parser("degraded-snapshots", help="查看隔离期冻结的降级排序快照")
    p_snap.add_argument("--canal-branch", default="", help="按支渠过滤")

    p_dirty = sub.add_parser("demo-dirty", help="演练脏查询退化、零结果轨迹与坏行隔离暂存")
    p_dirty.add_argument("--bundle", default=None, help="脏数据演练包 JSON 路径")

    p_stage = sub.add_parser("stage", help="暂存一批待发布目录 JSON 记录并隔离非法行")
    p_stage.add_argument("--batch-id", required=True, help="暂存批次编号")
    p_stage.add_argument("--input", required=True, help="待暂存 JSON 数组文件路径")
    p_stage.add_argument("--at", default="2026-12-02T11:00:00Z", help="操作时间戳")

    p_pub = sub.add_parser("publish", help="按预期世代乐观锁签发暂存批次")
    p_pub.add_argument("--batch-id", required=True, help="暂存批次编号")
    p_pub.add_argument("--expected-gen", type=int, required=True, help="预期当前目录世代号")
    p_pub.add_argument("--at", default="2026-12-02T11:05:00Z", help="操作时间戳")

    p_rest = sub.add_parser("restore", help="按预期世代乐观锁回滚至历史目录快照")
    p_rest.add_argument("--target-gen", type=int, required=True, help="目标历史快照世代号")
    p_rest.add_argument("--expected-gen", type=int, required=True, help="预期当前目录世代号")
    p_rest.add_argument("--at", default="2026-12-02T11:10:00Z", help="操作时间戳")

    p_verify = sub.add_parser("verify-receipt", help="校验历史回执是否仍然有效")
    p_verify.add_argument("--receipt-id", required=True, help="回执编号")

    p_fb = sub.add_parser("feedback", help="提交绑定回执的确认反馈")
    p_fb.add_argument("--receipt-id", required=True, help="回执编号")
    p_fb.add_argument("--note", default="cli_confirmed", help="反馈备注")
    p_fb.add_argument("--at", default="2026-12-02T11:15:00Z", help="反馈时间戳")

    return parser


def run_hyd_cli(argv: Optional[Sequence[str]] = None) -> int:
    """解析命令行参数并执行对应的灌区闸门错峰配水特征换版子命令。"""
    parser = build_hyd_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)

    if ns.command == "init-db":
        store, _ = _open_hyd_runtime(ns.db, auto_seed=False)
        try:
            seed_path = Path(ns.seed) if ns.seed else None
            res = load_hyd_baseline_seed(store.connection, seed_path=seed_path, force=bool(ns.force))
            res["db_path"] = str(store.hyd_db_path)
            _print_hyd_json(res)
            return 0
        finally:
            store.close()

    store, pipe = _open_hyd_runtime(ns.db, auto_seed=True)
    try:
        if ns.command == "status":
            _print_hyd_json(pipe.read_hyd_status())
            return 0

        if ns.command == "serve":
            srv = create_hyd_http_server(ns.host, ns.port, pipe)

            def _stop_handler(_signum: int, _frame: Any) -> None:
                raise KeyboardInterrupt()

            signal.signal(signal.SIGTERM, _stop_handler)
            sys.stdout.write(
                json.dumps(
                    {"event": "server_ready", "service": "hydrogate", "host": ns.host, "port": ns.port},
                    ensure_ascii=False,
                )
                + "\n"
            )
            sys.stdout.flush()
            try:
                srv.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
            finally:
                srv.server_close()
            return 0

        if ns.command == "plan-sluices":
            export_path = Path(ns.export_receipt) if ns.export_receipt else None
            out = pipe.execute_hyd_query(
                query_text=ns.query,
                at=ns.at,
                zone=ns.zone,
                limit=ns.limit,
                user_id=ns.user_id,
                subject_id=ns.subject_id,
                layer=ns.layer,
                history=ns.history or None,
                export_receipt_path=export_path,
                shift_demand_m3h=ns.shift_demand,
                canal_branch=ns.zone,
            )
            _print_hyd_json(out)
            return 0

        if ns.command == "meter-alarm":
            _print_hyd_json(pipe.raise_hyd_meter_alarm(ns.sluice_id, ns.at, ns.reason, ns.min_samples))
            return 0

        if ns.command == "meter-reset":
            _print_hyd_json(pipe.reset_hyd_meter(ns.sluice_id, ns.at))
            return 0

        if ns.command == "meter-status":
            _print_hyd_json({"meters": pipe.list_hyd_meter_states()})
            return 0

        if ns.command == "outage-begin":
            _print_hyd_json(pipe.begin_hyd_query_outage(ns.at, ns.reason))
            return 0

        if ns.command == "outage-recover":
            _print_hyd_json(pipe.recover_hyd_query_outage(ns.at))
            return 0

        if ns.command == "degraded-snapshots":
            _print_hyd_json({"snapshots": pipe.list_hyd_degraded_snapshots(ns.canal_branch)})
            return 0

        if ns.command == "demo-dirty":
            bundle = load_hyd_dirty_bundle(Path(ns.bundle) if ns.bundle else None)
            dq = bundle["dirty_query"]
            zq = bundle["zero_query"]
            dirty_res = pipe.execute_hyd_query(
                query_text=str(dq.get("text", "")),
                at=str(dq.get("at", "2026-12-02T10:00:00Z")),
                zone=str(dq.get("zone", "")),
                user_id=dq.get("user_id"),
                subject_id=str(dq.get("subject_id", "")),
                history=dq.get("history"),
            )
            zero_res = pipe.execute_hyd_query(
                query_text=str(zq.get("text", "")),
                at=str(zq.get("at", "2026-12-02T10:00:00Z")),
                zone=str(zq.get("zone", "")),
                user_id=zq.get("user_id"),
                subject_id=str(zq.get("subject_id", "")),
                history=zq.get("history"),
            )
            stage_res = pipe.stage_hyd_catalog_batch(
                batch_id=str(bundle.get("dirty_batch_id", "hyd-dirty-demo")),
                rows=list(bundle.get("stage_rows", [])),
                at="2026-12-02T10:05:00Z",
            )
            _print_hyd_json(
                {
                    "dirty_query_outcome": dirty_res["outcome_code"],
                    "dirty_match_count": len(dirty_res["sluice_plans"]),
                    "dirty_receipt_id": dirty_res["receipt"]["receipt_id"],
                    "zero_query_outcome": zero_res["outcome_code"],
                    "zero_relaxation_trace": zero_res["recall"]["relaxation_trace"],
                    "stage_isolation": stage_res,
                }
            )
            return 0

        if ns.command == "stage":
            rows = json.loads(Path(ns.input).read_text(encoding="utf-8"))
            _print_hyd_json(pipe.stage_hyd_catalog_batch(ns.batch_id, rows, ns.at))
            return 0

        if ns.command == "publish":
            _print_hyd_json(pipe.publish_hyd_catalog_batch(ns.batch_id, ns.expected_gen, ns.at))
            return 0

        if ns.command == "restore":
            _print_hyd_json(pipe.restore_hyd_catalog_generation(ns.target_gen, ns.expected_gen, ns.at))
            return 0

        if ns.command == "verify-receipt":
            chk = pipe.verify_hyd_receipt(ns.receipt_id)
            _print_hyd_json(chk)
            return 0 if chk["valid"] else 2

        if ns.command == "feedback":
            _print_hyd_json(pipe.submit_hyd_feedback(ns.receipt_id, ns.note, ns.at))
            return 0

        return 2
    except (SluiceGatePipelineConflictError, SluiceGatePipelineStaleReceiptError, SluiceGatePipelineQueryOutageError, ValueError) as exc:
        _print_hyd_json({"error": str(exc)})
        return 2
    finally:
        store.close()
