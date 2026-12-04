import json
from typing import Any, Dict, List, Sequence, Tuple

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem, SluiceGateRejectedRow

_HYD_EMPTY_SENTINELS = {"", "-", "n/a", "null", "none", "未知"}


def hyd_validate_stage_rows(
    hyd_raw_batch: Sequence[Dict[str, Any]],
) -> Tuple[List[SluiceGateCatalogItem], List[SluiceGateRejectedRow]]:
    hyd_ok: List[SluiceGateCatalogItem] = []
    hyd_bad: List[SluiceGateRejectedRow] = []
    hyd_seen_keys = set()

    for hyd_idx, hyd_rec in enumerate(hyd_raw_batch):
        if not isinstance(hyd_rec, dict):
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, "", "HYD_MALFORMED_ROW", "sluice row must be dict"))
            continue
        hyd_iid = str(hyd_rec.get("sluice_id", hyd_rec.get("item_id", ""))).strip()
        hyd_ttl = str(hyd_rec.get("title", hyd_rec.get("sluice_title", ""))).strip()
        hyd_zn = str(hyd_rec.get("canal_branch", hyd_rec.get("zone", ""))).strip()
        hyd_cd = str(hyd_rec.get("spec_code", hyd_rec.get("code", ""))).strip()

        if hyd_iid.lower() in _HYD_EMPTY_SENTINELS:
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_MISSING_ID", "missing sluice_id"))
            continue
        if hyd_iid in hyd_seen_keys:
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_DUPLICATE_BATCH_ID", "duplicate sluice_id"))
            continue
        if hyd_ttl.lower() in _HYD_EMPTY_SENTINELS or hyd_zn.lower() in _HYD_EMPTY_SENTINELS or hyd_cd.lower() in _HYD_EMPTY_SENTINELS:
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_MISSING_REQUIRED_FIELD", "sluice title/zone/code missing"))
            continue

        hyd_rtags = hyd_rec.get("tags", [])
        if not isinstance(hyd_rtags, list) or not [t for t in hyd_rtags if str(t).strip()]:
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_EMPTY_TAGS", "sluice tags empty"))
            continue
        hyd_tags = tuple(str(t).strip() for t in hyd_rtags if str(t).strip())

        try:
            hyd_mv = float(hyd_rec.get("flow_rate_m3h", hyd_rec.get("base_metric", -1.0)))
            hyd_sv = float(hyd_rec.get("hyd_base_score", hyd_rec.get("base_score", -1.0)))
            hyd_ep = max(1, int(hyd_rec.get("exposure_pos", 1)))
        except (TypeError, ValueError):
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_INVALID_NUMERIC", "invalid flow_rate_m3h or score"))
            continue

        if hyd_mv < 0.0:
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_NEGATIVE_METRIC", f"flow_rate_m3h {hyd_mv} < 0"))
            continue
        if not (0.0 <= hyd_sv <= 1.0):
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_SCORE_OUT_OF_RANGE", f"hyd_base_score {hyd_sv} out of range"))
            continue

        hyd_ws = str(hyd_rec.get("window_start", "2026-01-01T00:00:00Z")).strip()
        hyd_we = str(hyd_rec.get("window_end", "2027-06-01T00:00:00Z")).strip()
        if hyd_we <= hyd_ws:
            hyd_bad.append(SluiceGateRejectedRow(hyd_idx, hyd_iid, "HYD_INVALID_WINDOW", "hyd_win_end <= hyd_win_start"))
            continue

        hyd_std_keys = {
            "sluice_id", "item_id", "title", "sluice_title", "canal_branch", "zone",
            "spec_code", "code", "tags", "flow_rate_m3h", "base_metric",
            "hyd_base_score", "base_score", "exposure_pos", "is_new",
            "window_start", "window_end", "extra_meta",
        }
        hyd_meta = dict(hyd_rec.get("extra_meta", {})) if isinstance(hyd_rec.get("extra_meta"), dict) else {}
        for hyd_mk, hyd_mv2 in hyd_rec.items():
            if hyd_mk not in hyd_std_keys:
                hyd_meta[hyd_mk] = hyd_mv2

        hyd_seen_keys.add(hyd_iid)
        hyd_ok.append(
            SluiceGateCatalogItem(
                sluice_id=hyd_iid,
                sluice_title=hyd_ttl,
                canal_branch=hyd_zn,
                sluice_code=hyd_cd,
                hyd_tags=hyd_tags,
                flow_rate_m3h=hyd_mv,
                hyd_base_score=hyd_sv,
                sluice_exp_pos=hyd_ep,
                sluice_is_new=bool(hyd_rec.get("is_new", False)),
                hyd_win_start=hyd_ws,
                hyd_win_end=hyd_we,
                hyd_meta=hyd_meta,
            )
        )
    return hyd_ok, hyd_bad


def hyd_serialize_catalog(gate_units: Sequence[SluiceGateCatalogItem]) -> str:
    hyd_ord = sorted(gate_units, key=lambda x: x.sluice_id)
    return json.dumps([it.serialize_hyd_item() for it in hyd_ord], ensure_ascii=False, sort_keys=True)


def hyd_deserialize_catalog(hyd_blob: str) -> List[SluiceGateCatalogItem]:
    hyd_raw = json.loads(hyd_blob)
    hyd_out: List[SluiceGateCatalogItem] = []
    for hyd_e in hyd_raw:
        hyd_out.append(
            SluiceGateCatalogItem(
                sluice_id=str(hyd_e["sluice_id"]),
                sluice_title=str(hyd_e["title"]),
                canal_branch=str(hyd_e["canal_branch"]),
                sluice_code=str(hyd_e["spec_code"]),
                hyd_tags=tuple(hyd_e["tags"]),
                flow_rate_m3h=float(hyd_e["flow_rate_m3h"]),
                hyd_base_score=float(hyd_e["hyd_base_score"]),
                sluice_exp_pos=int(hyd_e.get("exposure_pos", 1)),
                sluice_is_new=bool(hyd_e.get("is_new", False)),
                hyd_win_start=str(hyd_e["window_start"]),
                hyd_win_end=str(hyd_e["window_end"]),
                hyd_meta=dict(hyd_e.get("extra_meta", {})),
            )
        )
    return hyd_out
