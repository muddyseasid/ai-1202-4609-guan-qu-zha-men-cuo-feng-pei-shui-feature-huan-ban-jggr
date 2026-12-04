"""灌区闸门错峰配水特征换版主业务编排管道：串联 7 个独立子包并维护四维版本同步。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from hydrogate.db_store import IrrigationLedger
from hydrogate.canal_intent.service import SluiceGateLexiconService
from hydrogate.sluice_catalog.service import SluiceGateCatalogConflictError, SluiceGateCatalogService
from hydrogate.water_right_gate.service import SluiceGateRestrictionService
from hydrogate.gate_recall.service import SluiceGateRecallService
from hydrogate.flow_feature_bridge.service import SluiceGateTelemetryService
from hydrogate.irrigation_scorer.service import SluiceGateRankerService
from hydrogate.dispatch_voucher.service import SluiceGateAuditService, SluiceGateStaleReceiptError


class SluicePlanPipeline:
    """负责灌区闸门错峰配水特征换版的在线检索、暂存发布、回滚、禁售更新与回执核验。"""

    def __init__(self, store: IrrigationLedger) -> None:
        self.hyd_store = store
        self.hyd_lock = threading.RLock()
        conn = store.connection
        self.hyd_lexicon = SluiceGateLexiconService(conn)
        self.hyd_catalog = SluiceGateCatalogService(conn)
        self.hyd_restriction = SluiceGateRestrictionService(conn)
        self.hyd_recall = SluiceGateRecallService()
        self.hyd_telemetry = SluiceGateTelemetryService(conn)
        self.hyd_ranker = SluiceGateRankerService(conn)
        self.hyd_audit = SluiceGateAuditService(conn)

    def read_hyd_status(self) -> Dict[str, Any]:
        """汇总数据库模式、表记录数、四维世代与熔断状态。"""
        with self.hyd_lock:
            editions = self.hyd_audit.read_hyd_editions()
            return {
                "service": "hydrogate",
                "title": "灌区闸门错峰配水特征换版",
                "mode": "feature_bridge",
                "db_path": str(self.hyd_store.hyd_db_path),
                "journal_mode": self.hyd_store.read_hyd_journal_mode(),
                "editions": editions.serialize_hyd_editions(),
                "active_schema": self.hyd_telemetry.active_hyd_schema(),
                "breaker_tripped": self.hyd_ranker.is_hyd_breaker_tripped(),
                "counts": self.hyd_store.fetch_hyd_counts(),
            }

    def execute_hyd_query(
        self,
        query_text: str,
        at: str = "2026-12-02T10:00:00Z",
        zone: str = "",
        limit: int = 5,
        user_id: Optional[str] = None,
        subject_id: str = "",
        layer: str = "",
        history: Optional[Sequence[str]] = None,
        export_receipt_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """执行从词典解析、禁售过滤、双路召回、双时点遥测到重排与回执签发的完整链路。"""
        with self.hyd_lock:
            parsed = self.hyd_lexicon.parse_hyd_request(
                query_text,
                at,
                history,
            )
            items = self.hyd_catalog.list_hyd_items()
            cat_gen = self.hyd_catalog.current_hyd_cat_gen()
            visibility = self.hyd_restriction.evaluate_hyd_items(
                items,
                at,
                user_id,
            )
            recall_res = self.hyd_recall.retrieve_hyd_candidates(
                parsed,
                items,
                visibility,
                zone,
            )
            bundle = self.hyd_telemetry.resolve_hyd_bundle(items, at)
            plan = self.hyd_ranker.rank_hyd_candidates(
                recall_res,
                items,
                bundle,
                limit,
                subject_id,
                layer,
                at,
            )
            slip = self.hyd_audit.issue_hyd_receipt(
                parsed,
                visibility,
                plan,
                cat_gen,
                bundle.hyd_tel_gen,
                at,
                export_receipt_path,
            )
            plan_data = plan.serialize_hyd_plan()
            return {
                "service": "hydrogate",
                "evaluated_at": at,
                "outcome_code": plan_data["outcome_code"],
                "sluice_plans": plan_data["sluice_plans"],
                "quota_allocation": plan_data["quota_allocation"],
                "experiment_arm": plan_data["experiment_arm"],
                "breaker_tripped": plan_data["breaker_tripped"],
                "breaker_reason": plan_data["breaker_reason"],
                "grounded_answer": plan_data["grounded_answer"],
                "query_analysis": parsed.serialize_hyd_query(),
                "visibility": visibility.serialize_hyd_visibility(),
                "recall": recall_res.serialize_hyd_recall(),
                "telemetry": bundle.serialize_hyd_bundle(),
                "receipt": slip.serialize_hyd_receipt(),
            }

    def upsert_hyd_lexicon_rule(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_lexicon.upsert_hyd_rule(payload, at)

    def list_hyd_lexicon_rules(self) -> List[Dict[str, Any]]:
        with self.hyd_lock:
            return [r.serialize_hyd_rule() for r in self.hyd_lexicon.list_hyd_rules()]

    def stage_hyd_catalog_batch(
        self,
        batch_id: str,
        rows: Sequence[Dict[str, Any]],
        at: str,
    ) -> Dict[str, Any]:
        with self.hyd_lock:
            summary = self.hyd_catalog.stage_hyd_batch(batch_id, rows, at)
            return summary.serialize_hyd_stage()

    def publish_hyd_catalog_batch(
        self,
        batch_id: str,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.hyd_lock:
            edition = self.hyd_catalog.publish_hyd_batch(batch_id, expected_generation, at)
            return edition.serialize_hyd_edition()

    def restore_hyd_catalog_generation(
        self,
        target_generation: int,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.hyd_lock:
            edition = self.hyd_catalog.restore_hyd_generation(target_generation, expected_generation, at)
            return edition.serialize_hyd_edition()

    def list_hyd_catalog_items(self) -> List[Dict[str, Any]]:
        with self.hyd_lock:
            return [it.serialize_hyd_item() for it in self.hyd_catalog.list_hyd_items()]

    def set_hyd_restriction(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_restriction.set_hyd_restriction(payload, at)

    def upsert_hyd_grant(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_restriction.upsert_hyd_grant(payload, at)

    def ingest_hyd_telemetry(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_telemetry.ingest_hyd_point(payload, at)

    def trip_hyd_breaker(self, reason: str, at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_ranker.trip_hyd_breaker(reason, at)

    def reset_hyd_breaker(self, at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_ranker.reset_hyd_breaker(at)

    def verify_hyd_receipt(self, receipt_id: str) -> Dict[str, Any]:
        with self.hyd_lock:
            chk = self.hyd_audit.verify_hyd_receipt(receipt_id)
            return chk.serialize_hyd_check()

    def submit_hyd_feedback(self, receipt_id: str, note: str, at: str) -> Dict[str, Any]:
        with self.hyd_lock:
            return self.hyd_audit.submit_hyd_feedback(receipt_id, note, at)


SluiceGatePipelineConflictError = SluiceGateCatalogConflictError
SluiceGatePipelineStaleReceiptError = SluiceGateStaleReceiptError
