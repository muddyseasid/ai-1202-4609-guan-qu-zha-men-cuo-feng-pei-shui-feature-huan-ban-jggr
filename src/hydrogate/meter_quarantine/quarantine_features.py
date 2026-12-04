"""隔离感知的流量特征构建与降级/实测双轨排序、当班需水可行性判定。"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from hydrogate.flow_feature_bridge.unit_adapter import (
    hyd_convert_to_canonical_unit,
    hyd_welford_standardize,
)
from hydrogate.flow_feature_bridge.contracts import SluiceGateTelemetryPoint
from hydrogate.meter_quarantine.contracts import (
    HYD_BASIS_MEASURED,
    HYD_BASIS_NOMINAL,
    HYD_METER_ISOLATED,
    HYD_METER_RESET_PENDING,
    HYD_RANK_DEGRADED,
    HYD_RANK_MEASURED,
    HydFlowFeature,
    HydPlanFeasibility,
    HydQuarantineDecision,
)
from hydrogate.meter_quarantine.service import SluiceGateMeterQuarantineService
from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem


def hyd_eligible_point_in_time(
    hyd_readings: Sequence[SluiceGateTelemetryPoint],
    hyd_at: str,
) -> Dict[str, SluiceGateTelemetryPoint]:
    """双时点（采样/到达均不晚于查询时刻）取每个闸口最新一条有效读数。"""
    hyd_latest: Dict[str, SluiceGateTelemetryPoint] = {}
    for obs in hyd_readings:
        if obs.hyd_sampled_at <= hyd_at and obs.hyd_arrived_at <= hyd_at:
            prev = hyd_latest.get(obs.sluice_id)
            if prev is None or (obs.hyd_sampled_at, obs.hyd_arrived_at) >= (
                prev.hyd_sampled_at,
                prev.hyd_arrived_at,
            ):
                hyd_latest[obs.sluice_id] = obs
    return hyd_latest


def hyd_build_flow_features(
    gate_units: Sequence[SluiceGateCatalogItem],
    hyd_readings: Sequence[SluiceGateTelemetryPoint],
    quarantine: SluiceGateMeterQuarantineService,
    hyd_at: str,
) -> Tuple[Dict[str, HydFlowFeature], List[HydQuarantineDecision], str]:
    """构建候选流量特征。

    硬性规则：
    1. 报警隔离闸口整体剔出候选，并产出可观测的剔除决策；
    2. 隔离读数在入库前已被闸门拒收，这里再按隔离状态做一次防御性排除，
       保证隔离读数不参与“任何候选”的 Welford 标准化（均值/方差都不含它）；
    3. 仅当全部候选都具备合格实测读数时才走 measured 标准化，
       任一候选缺测/复位冷却中则整组回退标称流量 degraded 排序。
    """
    latest = hyd_eligible_point_in_time(hyd_readings, hyd_at)
    meter_states = {m.sluice_id: m for m in quarantine.list_hyd_meter_states()}

    candidates: List[SluiceGateCatalogItem] = []
    decisions: List[HydQuarantineDecision] = []
    hyd_had_isolation = False
    for gate in sorted(gate_units, key=lambda x: x.sluice_id):
        st = meter_states.get(gate.sluice_id)
        if st is not None and st.hyd_state == HYD_METER_ISOLATED:
            hyd_had_isolation = True
            decisions.append(
                HydQuarantineDecision(
                    sluice_id=gate.sluice_id,
                    hyd_reason=st.hyd_reason or "HYD_FLOW_METER_ALARM",
                    hyd_meter_state=HYD_METER_ISOLATED,
                    hyd_alarm_at=st.hyd_alarm_at,
                )
            )
            continue
        candidates.append(gate)

    # 实测资格判定：复位冷却中、或无合格实测读数的候选都不可贡献实测特征。
    measured_values: Dict[str, float] = {}
    measured_reading: Dict[str, SluiceGateTelemetryPoint] = {}
    for gate in candidates:
        st = meter_states.get(gate.sluice_id)
        if st is not None and st.hyd_state == HYD_METER_RESET_PENDING:
            continue
        obs = latest.get(gate.sluice_id)
        if obs is None:
            continue
        try:
            canon, _ = hyd_convert_to_canonical_unit(obs.hyd_obs_val, obs.hyd_obs_unit)
        except ValueError:
            continue
        measured_values[gate.sluice_id] = canon
        measured_reading[gate.sluice_id] = obs

    # 规则：一旦发生报警隔离，即使剩余候选各自有实测读数，也整组回退标称降级排序——
    # 因为隔离闸口的读数被强制排除，跨候选标准化的总体已不完整，标称容量亦未实测。
    all_measured = (
        bool(candidates)
        and not hyd_had_isolation
        and len(measured_values) == len(candidates)
    )

    features: Dict[str, HydFlowFeature] = {}
    if all_measured:
        zmap = hyd_welford_standardize(measured_values)
        for gate in candidates:
            obs = measured_reading[gate.sluice_id]
            features[gate.sluice_id] = HydFlowFeature(
                sluice_id=gate.sluice_id,
                hyd_feature_value=measured_values[gate.sluice_id],
                hyd_zscore=zmap.get(gate.sluice_id, 0.0),
                hyd_basis=HYD_BASIS_MEASURED,
                hyd_source_kind="telemetry_live",
                hyd_sample_count=1,
            )
        ranking_mode = HYD_RANK_MEASURED
    else:
        # 降级：标称流量未实测，整组只用目录标称值做标准化，实测读数不参与降级标准化，
        # 以免隔离/缺测候选与正常候选量纲来源混杂。
        nominal_values = {gate.sluice_id: float(gate.flow_rate_m3h) for gate in candidates}
        zmap = hyd_welford_standardize(nominal_values)
        for gate in candidates:
            st = meter_states.get(gate.sluice_id)
            reason = "HYD_CATALOG_NOMINAL_FALLBACK"
            if st is not None and st.hyd_state == HYD_METER_RESET_PENDING:
                reason = "HYD_METER_RESET_PENDING_NOMINAL"
            elif gate.sluice_id not in measured_values:
                reason = "HYD_TELEMETRY_LATE_FALLBACK" if gate.sluice_id in {
                    o.sluice_id for o in hyd_readings
                } else "HYD_CATALOG_NOMINAL_FALLBACK"
            features[gate.sluice_id] = HydFlowFeature(
                sluice_id=gate.sluice_id,
                hyd_feature_value=float(gate.flow_rate_m3h),
                hyd_zscore=zmap.get(gate.sluice_id, 0.0),
                hyd_basis=HYD_BASIS_NOMINAL,
                hyd_source_kind="catalog_fallback",
                hyd_fallback_reason=reason,
                hyd_sample_count=0,
            )
        ranking_mode = HYD_RANK_DEGRADED

    return features, decisions, ranking_mode


def hyd_rank_by_flow(
    features: Dict[str, HydFlowFeature],
    hyd_limit: Optional[int] = None,
) -> List[HydFlowFeature]:
    """按流量特征降序（z 分高优先），同值按闸口编号稳定排序。"""
    ordered = sorted(features.values(), key=lambda f: (-f.hyd_zscore, f.sluice_id))
    if hyd_limit is not None:
        ordered = ordered[: max(0, int(hyd_limit))]
    return ordered


def hyd_evaluate_shift_feasibility(
    ranked: Sequence[HydFlowFeature],
    hyd_demand_m3h: float,
) -> HydPlanFeasibility:
    """当班需水容量校验：标称兜底方案显式标记为未实测。"""
    demand = float(hyd_demand_m3h)
    capacity = sum(float(f.hyd_feature_value) for f in ranked)
    basis = HYD_BASIS_MEASURED if ranked and all(f.hyd_basis == HYD_BASIS_MEASURED for f in ranked) else HYD_BASIS_NOMINAL
    verified = basis == HYD_BASIS_MEASURED
    shortfall = max(0.0, demand - capacity)
    feasible = bool(ranked) and capacity >= demand if demand > 0 else bool(ranked)
    return HydPlanFeasibility(
        hyd_demand_m3h=demand,
        hyd_capacity_m3h=capacity,
        hyd_feasible=feasible,
        hyd_shortfall_m3h=shortfall,
        hyd_basis=basis,
        hyd_verified=verified,
    )
