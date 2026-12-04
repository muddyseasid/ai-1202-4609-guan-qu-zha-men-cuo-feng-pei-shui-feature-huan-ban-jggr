"""M8 流量计报警隔离与降级排序的数据契约。

业务规则对应关系：
- 报警即隔离：报警闸口的隔离读数不得参与任何候选的流量特征标准化，也不进入候选集。
- 实测/标称双轨：标称流量能否撑住当班需水未实测，降级方案必须显式标记为未实测。
- 复位冷却：报警前采下的迟到数据不能恢复实测排序，需等待复位后的新采样到账。
- 中断冻结：服务中断期间的降级排序快照在恢复查询后继续沿用签发凭据。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

# 流量计生命周期状态
HYD_METER_NORMAL = "normal"          # 正常：读数可参与实测标准化
HYD_METER_ISOLATED = "isolated"      # 报警隔离：读数拒收，闸口剔出候选
HYD_METER_RESET_PENDING = "reset_pending"  # 已复位、等待新采样：报警前迟到数据拒收

HYD_METER_STATES: Tuple[str, ...] = (
    HYD_METER_NORMAL,
    HYD_METER_ISOLATED,
    HYD_METER_RESET_PENDING,
)

# 排序模式
HYD_RANK_MEASURED = "measured"   # 全部候选均有达标实测样本，按实测特征标准化排序
HYD_RANK_DEGRADED = "degraded"   # 存在隔离/复位/缺测，回退标称流量降级排序

# 方案流量依据
HYD_BASIS_MEASURED = "measured"
HYD_BASIS_NOMINAL = "nominal_unverified"

# 读数接入处置结果
HYD_READING_ACCEPTED = "accepted"
HYD_READING_QUARANTINED = "quarantined_rejected"
HYD_READING_STALE_PRE_RESET = "stale_pre_reset_rejected"


@dataclass(frozen=True)
class HydMeterState:
    """单个闸口流量计的隔离生命周期状态（持久化于 hyd_meter_quarantine）。"""

    sluice_id: str
    hyd_state: str
    hyd_alarm_at: str = ""
    hyd_reset_at: str = ""
    hyd_reason: str = ""
    hyd_post_reset_samples: int = 0
    hyd_min_samples: int = 1
    hyd_updated_at: str = ""

    def serialize_hyd_meter(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "meter_state": self.hyd_state,
            "alarm_at": self.hyd_alarm_at,
            "reset_at": self.hyd_reset_at,
            "reason_code": self.hyd_reason,
            "post_reset_samples": self.hyd_post_reset_samples,
            "min_required_samples": self.hyd_min_samples,
            "updated_at": self.hyd_updated_at,
            "measured_ready": self.hyd_state == HYD_METER_NORMAL
            and self.hyd_post_reset_samples >= max(1, self.hyd_min_samples),
        }


@dataclass(frozen=True)
class HydReadingIngestResult:
    """一次流量计读数接入的处置结论。"""

    sluice_id: str
    hyd_outcome: str
    hyd_meter_state: str
    hyd_sampled_at: str
    hyd_detail: str = ""
    hyd_persisted: bool = False

    def serialize_hyd_ingest(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "outcome": self.hyd_outcome,
            "meter_state": self.hyd_meter_state,
            "sampled_at": self.hyd_sampled_at,
            "detail": self.hyd_detail,
            "persisted": self.hyd_persisted,
        }


@dataclass(frozen=True)
class HydFlowFeature:
    """候选闸口参与排序的流量特征（已隔离闸口不会出现在其中）。"""

    sluice_id: str
    hyd_feature_value: float
    hyd_zscore: float
    hyd_basis: str
    hyd_source_kind: str
    hyd_fallback_reason: str = ""
    hyd_sample_count: int = 0

    def serialize_hyd_feature(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "feature_value": round(self.hyd_feature_value, 6),
            "z_score": round(self.hyd_zscore, 6),
            "flow_basis": self.hyd_basis,
            "source_kind": self.hyd_source_kind,
            "fallback_reason": self.hyd_fallback_reason,
            "sample_count": self.hyd_sample_count,
        }


@dataclass(frozen=True)
class HydPlanFeasibility:
    """轮灌方案对当班需水的容量可行性结论。"""

    hyd_demand_m3h: float
    hyd_capacity_m3h: float
    hyd_feasible: bool
    hyd_shortfall_m3h: float
    hyd_basis: str
    hyd_verified: bool

    def serialize_hyd_feasibility(self) -> Dict[str, Any]:
        return {
            "shift_demand_m3h": round(self.hyd_demand_m3h, 6),
            "planned_capacity_m3h": round(self.hyd_capacity_m3h, 6),
            "feasible": self.hyd_feasible,
            "shortfall_m3h": round(self.hyd_shortfall_m3h, 6),
            "capacity_basis": self.hyd_basis,
            "capacity_verified": self.hyd_verified,
        }


@dataclass(frozen=True)
class HydQuarantineDecision:
    """查询链路上报警隔离闸口的可观测剔除记录。"""

    sluice_id: str
    hyd_reason: str
    hyd_meter_state: str
    hyd_alarm_at: str

    def serialize_hyd_decision(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "reason_code": self.hyd_reason,
            "meter_state": self.hyd_meter_state,
            "alarm_at": self.hyd_alarm_at,
        }


@dataclass(frozen=True)
class HydDegradedSnapshot:
    """服务中断期间冻结的降级排序快照，恢复后仍按其签发凭据。"""

    hyd_snapshot_id: str
    canal_branch: str
    hyd_created_at: str
    hyd_ranking_mode: str
    hyd_ranked_ids: Tuple[str, ...]
    hyd_editions: Dict[str, int]
    hyd_isolated_ids: Tuple[str, ...] = field(default_factory=tuple)
    hyd_reason: str = ""

    def serialize_hyd_snapshot(self) -> Dict[str, Any]:
        return {
            "snapshot_id": self.hyd_snapshot_id,
            "canal_branch": self.canal_branch,
            "created_at": self.hyd_created_at,
            "ranking_mode": self.hyd_ranking_mode,
            "ranked_ids": list(self.hyd_ranked_ids),
            "isolated_ids": list(self.hyd_isolated_ids),
            "bound_editions": dict(self.hyd_editions),
            "reason": self.hyd_reason,
        }


@dataclass(frozen=True)
class HydOutageState:
    """查询服务中断/恢复状态。"""

    hyd_outage_active: bool
    hyd_started_at: str = ""
    hyd_recovered_at: str = ""
    hyd_reason: str = ""

    def serialize_hyd_outage(self) -> Dict[str, Any]:
        return {
            "outage_active": self.hyd_outage_active,
            "started_at": self.hyd_started_at,
            "recovered_at": self.hyd_recovered_at,
            "reason": self.hyd_reason,
        }
