"""灌区闸门错峰配水特征换版后端服务包。"""

from hydrogate.db_store import IrrigationLedger, resolve_hyd_db_path
from hydrogate.pipeline import SluicePlanPipeline
from hydrogate.seed_loader import load_hyd_baseline_seed, load_hyd_dirty_bundle

PACKAGE_NAME = "hydrogate"
SERVICE_TITLE = "灌区闸门错峰配水特征换版"
DEFAULT_PORT = 18248
DEFAULT_ENDPOINT = "/api/v1/sluices"
METRIC_FIELD = "flow_rate_m3h"
METRIC_UNIT = "m3/h"
ALT_METRIC_UNIT = "L/s"
ZONE_FIELD = "canal_branch"
ARCHETYPE_MODE = "feature_bridge"
RESULT_COLLECTION_KEY = "sluice_plans"


def describe_hyd_package() -> dict[str, object]:
    """返回服务包元信息，便于自检与路由清单核对。"""
    return {
        "package": PACKAGE_NAME,
        "title": SERVICE_TITLE,
        "port": DEFAULT_PORT,
        "endpoint": DEFAULT_ENDPOINT,
        "metric": METRIC_FIELD,
        "unit": METRIC_UNIT,
        "zone_field": ZONE_FIELD,
        "mode": ARCHETYPE_MODE,
    }


__all__ = [
    "ARCHETYPE_MODE",
    "DEFAULT_ENDPOINT",
    "DEFAULT_PORT",
    "METRIC_FIELD",
    "METRIC_UNIT",
    "PACKAGE_NAME",
    "RESULT_COLLECTION_KEY",
    "SERVICE_TITLE",
    "ZONE_FIELD",
    "IrrigationLedger",
    "SluicePlanPipeline",
    "describe_hyd_package",
    "load_hyd_baseline_seed",
    "load_hyd_dirty_bundle",
    "resolve_hyd_db_path",
]
