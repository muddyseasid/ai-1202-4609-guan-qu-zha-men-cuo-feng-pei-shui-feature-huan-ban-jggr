from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class SluiceGateTelemetryPoint:
    sluice_id: str
    hyd_obs_val: float
    hyd_obs_unit: str
    hyd_schema_ver: str
    hyd_sampled_at: str
    hyd_arrived_at: str
    hyd_exp_arm: str = ""
    hyd_arm_impr: int = 0
    hyd_arm_fail: int = 0

    def serialize_hyd_point(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "raw_value": self.hyd_obs_val,
            "unit": self.hyd_obs_unit,
            "schema_ver": self.hyd_schema_ver,
            "sampled_at": self.hyd_sampled_at,
            "ingested_at": self.hyd_arrived_at,
            "arm": self.hyd_exp_arm,
            "exposures": self.hyd_arm_impr,
            "failures": self.hyd_arm_fail,
        }


@dataclass(frozen=True)
class SluiceGateResolvedSignal:
    sluice_id: str
    hyd_canon_val: float
    hyd_obs_unit: str
    hyd_zscore: float
    hyd_src_kind: str
    hyd_schema_ver: str
    hyd_fb_reason: str = ""
    hyd_decay: float = 1.0

    def serialize_hyd_signal(self) -> Dict[str, Any]:
        return {
            "sluice_id": self.sluice_id,
            "canonical_value": round(self.hyd_canon_val, 6),
            "unit": self.hyd_obs_unit,
            "z_score": round(self.hyd_zscore, 6),
            "source_kind": self.hyd_src_kind,
            "schema_ver": self.hyd_schema_ver,
            "fallback_reason": self.hyd_fb_reason,
            "decay_factor": round(self.hyd_decay, 6),
        }


@dataclass(frozen=True)
class SluiceGateGuardrailSummary:
    hyd_ctrl_n: int = 0
    hyd_trt_n: int = 0
    hyd_trt_fail: int = 0
    hyd_chi2: float = 0.0
    hyd_fail_rate: float = 0.0
    hyd_breached: bool = False
    hyd_breach_msg: str = ""

    def serialize_hyd_guardrail(self) -> Dict[str, Any]:
        return {
            "control_exposures": self.hyd_ctrl_n,
            "treatment_exposures": self.hyd_trt_n,
            "treatment_failures": self.hyd_trt_fail,
            "srm_chi2": round(self.hyd_chi2, 6),
            "failure_rate": round(self.hyd_fail_rate, 6),
            "breached": self.hyd_breached,
            "breach_reason": self.hyd_breach_msg,
        }


@dataclass(frozen=True)
class SluiceGateSignalBundle:
    hyd_tel_gen: int
    hyd_active_schema: str
    hyd_signals: Dict[str, "SluiceGateResolvedSignal"] = field(default_factory=dict)
    hyd_guardrail: "SluiceGateGuardrailSummary" = field(default_factory=SluiceGateGuardrailSummary)
    hyd_quarantined_ids: Tuple[str, ...] = field(default_factory=tuple)
    hyd_meter_states: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)

    def serialize_hyd_bundle(self) -> Dict[str, Any]:
        return {
            "telemetry_generation": self.hyd_tel_gen,
            "active_schema": self.hyd_active_schema,
            "signals": {k: v.serialize_hyd_signal() for k, v in sorted(self.hyd_signals.items())},
            "guardrail": self.hyd_guardrail.serialize_hyd_guardrail(),
            "quarantined_ids": list(self.hyd_quarantined_ids),
            "meter_states": [dict(m) for m in self.hyd_meter_states],
        }
