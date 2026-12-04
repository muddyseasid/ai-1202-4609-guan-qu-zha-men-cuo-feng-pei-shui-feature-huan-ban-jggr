"""灌区闸门错峰配水特征换版 SQLite WAL 持久化存储层。"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Dict, Optional, Tuple

DEFAULT_HYD_DB_REL = Path("data/hydrogate_ledger.sqlite3")
HYD_EDITION_SLOTS: Tuple[str, ...] = ("lexicon", "catalog", "restriction", "telemetry")


def resolve_hyd_db_path(explicit_path: Optional[str] = None) -> Path:
    """按参数与环境变量 HYDROGATE_DB_PATH 解析 SQLite 数据库文件路径。"""
    raw_path = explicit_path or os.environ.get("HYDROGATE_DB_PATH", "").strip()
    if raw_path:
        return Path(raw_path).expanduser()
    return DEFAULT_HYD_DB_REL


def _build_hyd_schema_statements() -> Tuple[str, ...]:
    """构造灌区闸门错峰配水特征换版所需的 9 张业务与版本台账表 DDL。"""
    return (
        """
        CREATE TABLE IF NOT EXISTS hyd_edition_ledger (
            hyd_domain_slot TEXT PRIMARY KEY,
            hyd_generation INTEGER NOT NULL,
            hyd_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_lexicon_rules (
            hyd_rule_id TEXT PRIMARY KEY,
            hyd_alias_src TEXT NOT NULL,
            hyd_canon_dst TEXT NOT NULL,
            hyd_rule_prio INTEGER NOT NULL,
            hyd_equiv_grp TEXT NOT NULL,
            hyd_eff_start TEXT NOT NULL,
            hyd_eff_end TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_active_sluices (
            sluice_id TEXT PRIMARY KEY,
            sluice_title TEXT NOT NULL,
            canal_branch TEXT NOT NULL,
            sluice_code TEXT NOT NULL,
            sluice_tags_json TEXT NOT NULL,
            flow_rate_m3h REAL NOT NULL,
            hyd_base_score REAL NOT NULL,
            sluice_exp_pos INTEGER NOT NULL,
            sluice_is_new INTEGER NOT NULL,
            hyd_win_start TEXT NOT NULL,
            hyd_win_end TEXT NOT NULL,
            sluice_meta_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_staged_sluices (
            hyd_batch_id TEXT NOT NULL,
            sluice_id TEXT NOT NULL,
            hyd_snapshot_json TEXT NOT NULL,
            hyd_updated_at TEXT NOT NULL,
            PRIMARY KEY (hyd_batch_id, sluice_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_catalog_snapshots (
            hyd_generation INTEGER PRIMARY KEY,
            hyd_source_action TEXT NOT NULL,
            hyd_updated_at TEXT NOT NULL,
            hyd_snapshot_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_restriction_rules (
            sluice_id TEXT NOT NULL,
            hyd_block_reason TEXT NOT NULL,
            hyd_win_start TEXT NOT NULL,
            hyd_win_end TEXT NOT NULL,
            hyd_is_blocked INTEGER NOT NULL,
            PRIMARY KEY (sluice_id, hyd_win_start)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_telemetry_feed (
            sluice_id TEXT NOT NULL,
            hyd_obs_val REAL NOT NULL,
            hyd_obs_unit TEXT NOT NULL,
            hyd_schema_ver TEXT NOT NULL,
            hyd_sampled_at TEXT NOT NULL,
            hyd_arrived_at TEXT NOT NULL,
            hyd_exp_arm TEXT NOT NULL,
            hyd_arm_impr INTEGER NOT NULL,
            hyd_arm_fail INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_issued_receipts (
            hyd_receipt_id TEXT PRIMARY KEY,
            hyd_issued_at TEXT NOT NULL,
            hyd_query_text TEXT NOT NULL,
            hyd_outcome_code TEXT NOT NULL,
            hyd_editions_json TEXT NOT NULL,
            hyd_edition_digest TEXT NOT NULL,
            hyd_result_ids_json TEXT NOT NULL,
            hyd_feedback_cnt INTEGER NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_runtime_state (
            hyd_state_key TEXT PRIMARY KEY,
            hyd_state_json TEXT NOT NULL,
            hyd_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_meter_quarantine (
            sluice_id TEXT PRIMARY KEY,
            hyd_meter_state TEXT NOT NULL,
            hyd_alarm_at TEXT NOT NULL,
            hyd_reset_at TEXT NOT NULL,
            hyd_reason TEXT NOT NULL,
            hyd_post_reset_samples INTEGER NOT NULL,
            hyd_min_samples INTEGER NOT NULL,
            hyd_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_outage_state (
            hyd_state_key TEXT PRIMARY KEY,
            hyd_state_json TEXT NOT NULL,
            hyd_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS hyd_degraded_snapshots (
            hyd_snapshot_id TEXT PRIMARY KEY,
            canal_branch TEXT NOT NULL,
            hyd_created_at TEXT NOT NULL,
            hyd_snapshot_json TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_hyd_tel_item ON hyd_telemetry_feed (sluice_id, hyd_sampled_at)",
        "CREATE INDEX IF NOT EXISTS idx_hyd_rest_item ON hyd_restriction_rules (sluice_id, hyd_is_blocked)",
        "CREATE INDEX IF NOT EXISTS idx_hyd_meter_state ON hyd_meter_quarantine (hyd_meter_state)",
        "CREATE INDEX IF NOT EXISTS idx_hyd_deg_snap ON hyd_degraded_snapshots (canal_branch, hyd_created_at)",
    )


class IrrigationLedger:
    """管理灌区闸门错峰配水特征换版的 SQLite WAL 连接、表结构初始化与状态统计。"""

    def __init__(self, db_path: Path) -> None:
        self.hyd_db_path = Path(db_path)
        self.hyd_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._hyd_conn: sqlite3.Connection = sqlite3.connect(
            str(self.hyd_db_path),
            check_same_thread=False,
            timeout=15.0,
        )
        self._hyd_conn.execute("PRAGMA journal_mode=WAL")
        self._hyd_conn.execute("PRAGMA synchronous=NORMAL")
        self._hyd_conn.execute("PRAGMA foreign_keys=ON")
        self._hyd_conn.execute("PRAGMA busy_timeout=5000")
        self.initialize_hyd_schema()

    @property
    def connection(self) -> sqlite3.Connection:
        return self._hyd_conn

    def initialize_hyd_schema(self, init_at: str = "2026-12-01T00:00:00Z") -> None:
        with self._hyd_conn:
            for ddl_sql in _build_hyd_schema_statements():
                self._hyd_conn.execute(ddl_sql)
            for slot_name in HYD_EDITION_SLOTS:
                self._hyd_conn.execute(
                    "INSERT OR IGNORE INTO hyd_edition_ledger (hyd_domain_slot, hyd_generation, hyd_updated_at) VALUES (?, ?, ?)",
                    (slot_name, 1, init_at),
                )

    def fetch_hyd_counts(self) -> Dict[str, int]:
        """返回关键表当前记录数，用于健康检查与运维巡检。"""
        table_map = {
            "lexicon_rules": "hyd_lexicon_rules",
            "sluices": "hyd_active_sluices",
            "staged_rows": "hyd_staged_sluices",
            "snapshots": "hyd_catalog_snapshots",
            "restrictions": "hyd_restriction_rules",
            "telemetry_points": "hyd_telemetry_feed",
            "receipts": "hyd_issued_receipts",
            "meter_quarantine": "hyd_meter_quarantine",
            "degraded_snapshots": "hyd_degraded_snapshots",
        }
        counts: Dict[str, int] = {}
        for label, tbl_name in table_map.items():
            row = self._hyd_conn.execute(f"SELECT COUNT(1) FROM {tbl_name}").fetchone()
            counts[label] = int(row[0]) if row else 0
        return counts

    def read_hyd_journal_mode(self) -> str:
        row = self._hyd_conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def close(self) -> None:
        if self._hyd_conn is not None:
            self._hyd_conn.close()
