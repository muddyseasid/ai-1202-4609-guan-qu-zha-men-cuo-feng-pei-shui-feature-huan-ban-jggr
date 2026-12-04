"""灌区闸门错峰配水特征换版基线样例数据与脏场景数据装载器。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_HYD_SEED_REL = Path("sample_data/baseline_seed.json")
DEFAULT_HYD_DIRTY_REL = Path("sample_data/dirty_scenario.json")


def locate_hyd_asset(rel_path: Path) -> Path:
    """从当前工作目录或包上级目录定位样例 JSON 文件。"""
    if rel_path.is_file():
        return rel_path
    pkg_root = Path(__file__).resolve().parents[2]
    candidate = pkg_root / rel_path
    if candidate.is_file():
        return candidate
    raise FileNotFoundError(f"HYD_ASSET_NOT_FOUND:{rel_path}")


def load_hyd_dirty_bundle(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取脏数据演练包（含脏查询、零结果查询与含坏行的暂存批次）。"""
    target = Path(path) if path is not None else locate_hyd_asset(DEFAULT_HYD_DIRTY_REL)
    return json.loads(target.read_text(encoding="utf-8"))


def _seed_hyd_is_populated(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT COUNT(1) FROM hyd_active_sluices").fetchone()
    return bool(row and int(row[0]) > 0)


def load_hyd_baseline_seed(
    conn: sqlite3.Connection,
    seed_path: Optional[Path] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """幂等装载灌区闸门错峰配水特征换版基线词典、主目录、限制项、授权与遥测读数。"""
    if _seed_hyd_is_populated(conn) and not force:
        cat_cnt = int(conn.execute("SELECT COUNT(1) FROM hyd_active_sluices").fetchone()[0])
        return {"seeded": False, "reason": "already_populated", "sluices_count": cat_cnt}

    target = Path(seed_path) if seed_path is not None else locate_hyd_asset(DEFAULT_HYD_SEED_REL)
    payload = json.loads(target.read_text(encoding="utf-8"))
    init_at = str(payload.get("seeded_at", "2026-12-01T00:00:00Z"))

    with conn:
        if force:
            for tbl in (
                "hyd_lexicon_rules",
                "hyd_active_sluices",
                "hyd_staged_sluices",
                "hyd_catalog_snapshots",
                "hyd_restriction_rules",
                "hyd_telemetry_feed",
                "hyd_issued_receipts",
                "hyd_runtime_state",
                "hyd_meter_quarantine",
                "hyd_outage_state",
                "hyd_degraded_snapshots",
            ):
                conn.execute(f"DELETE FROM {tbl}")
            for slot in ("lexicon", "catalog", "restriction", "telemetry"):
                conn.execute(
                    "INSERT OR REPLACE INTO hyd_edition_ledger (hyd_domain_slot, hyd_generation, hyd_updated_at) VALUES (?, ?, ?)",
                    (slot, 1, init_at),
                )

        for rule in payload.get("lexicon", []):
            conn.execute(
                "INSERT OR REPLACE INTO hyd_lexicon_rules "
                "(hyd_rule_id, hyd_alias_src, hyd_canon_dst, hyd_rule_prio, hyd_equiv_grp, hyd_eff_start, hyd_eff_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(rule["rule_id"]),
                    str(rule["source"]),
                    str(rule["canonical"]),
                    int(rule.get("priority", 10)),
                    str(rule.get("equiv_group", "")),
                    str(rule.get("eff_start", "2026-01-01T00:00:00Z")),
                    str(rule.get("eff_end", "2027-01-01T00:00:00Z")),
                ),
            )

        snapshot_items = []
        for row in payload.get("items", []):
            extra = dict(row.get("extra_meta", {}))
            tags = list(row.get("tags", []))
            conn.execute(
                "INSERT OR REPLACE INTO hyd_active_sluices "
                "(sluice_id, sluice_title, canal_branch, sluice_code, sluice_tags_json, flow_rate_m3h, "
                "hyd_base_score, sluice_exp_pos, sluice_is_new, hyd_win_start, hyd_win_end, sluice_meta_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(row["item_id"]),
                    str(row["title"]),
                    str(row["zone"]),
                    str(row["code"]),
                    json.dumps(tags, ensure_ascii=False),
                    float(row["base_metric"]),
                    float(row["base_score"]),
                    int(row.get("exposure_pos", 1)),
                    1 if row.get("is_new", False) else 0,
                    str(row.get("window_start", "2026-01-01T00:00:00Z")),
                    str(row.get("window_end", "2027-06-01T00:00:00Z")),
                    json.dumps(extra, ensure_ascii=False),
                ),
            )
            snapshot_items.append(
                {
                    "sluice_id": str(row["item_id"]),
                    "title": str(row["title"]),
                    "canal_branch": str(row["zone"]),
                    "spec_code": str(row["code"]),
                    "tags": tags,
                    "flow_rate_m3h": float(row["base_metric"]),
                    "hyd_base_score": float(row["base_score"]),
                    "exposure_pos": int(row.get("exposure_pos", 1)),
                    "is_new": bool(row.get("is_new", False)),
                    "window_start": str(row.get("window_start", "2026-01-01T00:00:00Z")),
                    "window_end": str(row.get("window_end", "2027-06-01T00:00:00Z")),
                    "extra_meta": extra,
                }
            )

        conn.execute(
            "INSERT OR REPLACE INTO hyd_catalog_snapshots (hyd_generation, hyd_source_action, hyd_updated_at, hyd_snapshot_json) "
            "VALUES (?, ?, ?, ?)",
            (1, "seed_baseline", init_at, json.dumps(snapshot_items, ensure_ascii=False)),
        )

        for rest in payload.get("restrictions", []):
            conn.execute(
                "INSERT OR REPLACE INTO hyd_restriction_rules "
                "(sluice_id, hyd_block_reason, hyd_win_start, hyd_win_end, hyd_is_blocked) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    str(rest["item_id"]),
                    str(rest.get("reason", "HYD_HOLD")),
                    str(rest.get("win_start", "2026-01-01T00:00:00Z")),
                    str(rest.get("win_end", "2027-01-01T00:00:00Z")),
                    1 if rest.get("suspended", True) else 0,
                ),
            )

        for grant in payload.get("grants", []):
            uid = str(grant["user_id"]).strip()
            if uid:
                conn.execute(
                    "INSERT OR REPLACE INTO hyd_runtime_state (hyd_state_key, hyd_state_json, hyd_updated_at) "
                    "VALUES (?, ?, ?)",
                    (f"hyd_grant:{uid}", json.dumps(grant, ensure_ascii=False), init_at),
                )

        for pt in payload.get("telemetry", []):
            conn.execute(
                "INSERT INTO hyd_telemetry_feed "
                "(sluice_id, hyd_obs_val, hyd_obs_unit, hyd_schema_ver, hyd_sampled_at, hyd_arrived_at, "
                "hyd_exp_arm, hyd_arm_impr, hyd_arm_fail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(pt["item_id"]),
                    float(pt["value"]),
                    str(pt.get("unit", "m3/h")),
                    str(pt.get("schema_ver", "v2")),
                    str(pt.get("sampled_at", init_at)),
                    str(pt.get("ingested_at", init_at)),
                    str(pt.get("arm", "")),
                    int(pt.get("exposures", 0)),
                    int(pt.get("failures", 0)),
                ),
            )

        conn.execute(
            "INSERT OR REPLACE INTO hyd_runtime_state (hyd_state_key, hyd_state_json, hyd_updated_at) VALUES (?, ?, ?)",
            ("hyd_telemetry_schema", "v2", init_at),
        )

    return {
        "seeded": True,
        "lexicon_count": len(payload.get("lexicon", [])),
        "sluices_count": len(payload.get("items", [])),
        "restriction_count": len(payload.get("restrictions", [])),
        "telemetry_count": len(payload.get("telemetry", [])),
        "grant_count": len(payload.get("grants", [])),
    }
