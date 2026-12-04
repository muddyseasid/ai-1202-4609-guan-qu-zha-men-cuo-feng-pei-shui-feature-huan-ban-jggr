from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Dict, List, Sequence, Tuple

from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.flow_feature_bridge.contracts import (
    SluiceGateGuardrailSummary,
    SluiceGateResolvedSignal,
    SluiceGateTelemetryPoint,
)

_HYD_PRI_UNIT = "m3/h"
_HYD_ALT_UNIT = "L/s"
_HYD_ALT_SCALE = Decimal("3.6000000000")


def hyd_convert_to_canonical_unit(hyd_val: float, hyd_unit: str) -> Tuple[float, str]:
    hyd_cu = hyd_unit.strip()
    hyd_dv = Decimal(str(hyd_val))
    if hyd_cu == _HYD_PRI_UNIT:
        hyd_q = hyd_dv.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(hyd_q), _HYD_PRI_UNIT
    if hyd_cu == _HYD_ALT_UNIT:
        hyd_c = (hyd_dv * _HYD_ALT_SCALE).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(hyd_c), _HYD_PRI_UNIT
    raise ValueError(f"HYD_UNSUPPORTED_UNIT: {hyd_cu}")


def hyd_welford_standardize(hyd_vals: Dict[str, float], hyd_eps: float = 1e-9) -> Dict[str, float]:
    if not hyd_vals:
        return {}
    hyd_keys = sorted(hyd_vals)
    hyd_n = 0
    hyd_mu = 0.0
    hyd_m2 = 0.0
    for hyd_k in hyd_keys:
        hyd_x = float(hyd_vals[hyd_k])
        hyd_n += 1
        hyd_d1 = hyd_x - hyd_mu
        hyd_mu += hyd_d1 / hyd_n
        hyd_d2 = hyd_x - hyd_mu
        hyd_m2 += hyd_d1 * hyd_d2
    hyd_var = max(0.0, hyd_m2 / hyd_n)
    hyd_den = math.sqrt(hyd_var + hyd_eps)
    return {hyd_k: (float(hyd_vals[hyd_k]) - hyd_mu) / hyd_den for hyd_k in hyd_keys}


def hyd_time_decay(hyd_samp_iso: str, hyd_at: str, hyd_hl_h: float = 24.0) -> float:
    hyd_t0 = datetime.fromisoformat(hyd_samp_iso.replace("Z", "+00:00"))
    hyd_t1 = datetime.fromisoformat(hyd_at.replace("Z", "+00:00"))
    hyd_age = max(0.0, (hyd_t1 - hyd_t0).total_seconds() / 3600.0)
    return math.exp(-math.log(2.0) * hyd_age / max(1.0, hyd_hl_h))


def hyd_compute_srm_guardrail(
    hyd_readings: Sequence[SluiceGateTelemetryPoint],
    hyd_at: str,
) -> SluiceGateGuardrailSummary:
    _ = (hyd_readings, hyd_at)
    return SluiceGateGuardrailSummary()


def hyd_resolve_point_in_time_signals(
    gate_units: Sequence[SluiceGateCatalogItem],
    hyd_readings: Sequence[SluiceGateTelemetryPoint],
    hyd_at: str,
) -> Dict[str, SluiceGateResolvedSignal]:
    hyd_latest: Dict[str, SluiceGateTelemetryPoint] = {}
    hyd_late = set()
    for hyd_obs in hyd_readings:
        if hyd_obs.hyd_sampled_at <= hyd_at and hyd_obs.hyd_arrived_at <= hyd_at:
            hyd_prev = hyd_latest.get(hyd_obs.sluice_id)
            if hyd_prev is None or (hyd_obs.hyd_sampled_at, hyd_obs.hyd_arrived_at) >= (hyd_prev.hyd_sampled_at, hyd_prev.hyd_arrived_at):
                hyd_latest[hyd_obs.sluice_id] = hyd_obs
        else:
            hyd_late.add(hyd_obs.sluice_id)

    hyd_nums: Dict[str, float] = {}
    hyd_st: Dict[str, Tuple[str, str, str, float]] = {}
    for gate_unit in sorted(gate_units, key=lambda x: x.sluice_id):
        hyd_obs = hyd_latest.get(gate_unit.sluice_id)
        if hyd_obs is not None:
            try:
                hyd_cv, _ = hyd_convert_to_canonical_unit(hyd_obs.hyd_obs_val, hyd_obs.hyd_obs_unit)
                hyd_dc = hyd_time_decay(hyd_obs.hyd_sampled_at, hyd_at)
                hyd_nums[gate_unit.sluice_id] = hyd_cv
                hyd_st[gate_unit.sluice_id] = ("telemetry_live", hyd_obs.hyd_schema_ver, "", hyd_dc)
                continue
            except ValueError:
                pass
        hyd_fbr = "HYD_TELEMETRY_LATE_FALLBACK" if gate_unit.sluice_id in hyd_late else "HYD_CATALOG_NOMINAL_FALLBACK"
        hyd_nums[gate_unit.sluice_id] = float(gate_unit.flow_rate_m3h)
        hyd_st[gate_unit.sluice_id] = ("catalog_fallback", "nominal", hyd_fbr, 1.0)

    hyd_zmap = hyd_welford_standardize(hyd_nums)
    hyd_res: Dict[str, SluiceGateResolvedSignal] = {}
    for hyd_iid in sorted(hyd_nums):
        hyd_sk, hyd_sv, hyd_fb, hyd_dc = hyd_st[hyd_iid]
        hyd_res[hyd_iid] = SluiceGateResolvedSignal(
            sluice_id=hyd_iid,
            hyd_canon_val=hyd_nums[hyd_iid],
            hyd_obs_unit=_HYD_PRI_UNIT,
            hyd_zscore=hyd_zmap.get(hyd_iid, 0.0),
            hyd_src_kind=hyd_sk,
            hyd_schema_ver=hyd_sv,
            hyd_fb_reason=hyd_fb,
            hyd_decay=hyd_dc,
        )
    return hyd_res
