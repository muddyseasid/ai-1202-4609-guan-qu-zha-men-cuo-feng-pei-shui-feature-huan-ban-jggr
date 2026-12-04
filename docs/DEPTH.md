# 灌区闸门错峰配水特征换版架构与工程深度登记

- **所属领域**：AI/ML — 搜索与推荐（线上特征版本兼容与兜底）
- **服务角色**：面向灌区水情调度工程师，承接支渠错峰轮灌时段推荐请求并输出兼容流量单位换版与缺测兜底的闸门配水方案
- **运行依赖**：Python 3.11 纯标准库（零第三方依赖），持久化基于 SQLite WAL 与原子 JSON 导出
- **跨模块版本传播**：词典（lexicon）、目录（catalog）、限制/授权（restriction）、遥测（telemetry）四维世代号经 SQLite 台账单调推进，并在回执核验与反馈提交时严格校对

## 功能模块

| 编号 | 模块名称 | 职责摘要 | 核心文件 | 验证测试 |
| --- | --- | --- | --- | --- |
| M1 | 支渠闸口名称规范 | 解析灌区支渠别名与轮灌时段并记录原始文本偏移。 | `src/hydrogate/canal_intent/contracts.py`, `src/hydrogate/canal_intent/sluice_vocab.py`, `src/hydrogate/canal_intent/service.py` | `tests/test_canal_intent.py` |
| M2 | 闸门台账版本签发 | 隔离坏行参数并支持乐观锁增量发布与撤单回滚。 | `src/hydrogate/sluice_catalog/contracts.py`, `src/hydrogate/sluice_catalog/gate_editions.py`, `src/hydrogate/sluice_catalog/service.py` | `tests/test_sluice_catalog.py` |
| M3 | 水权配额与维修禁启 | 按半开轮灌窗口与检修停水指令硬性拦截禁用闸口。 | `src/hydrogate/water_right_gate/contracts.py`, `src/hydrogate/water_right_gate/allocation_guard.py`, `src/hydrogate/water_right_gate/service.py` | `tests/test_water_right_gate.py` |
| M4 | 支渠拓扑与需求召回 | 结合支渠倒排与需水曲线通道进行秩融合召回。 | `src/hydrogate/gate_recall/contracts.py`, `src/hydrogate/gate_recall/branch_matcher.py`, `src/hydrogate/gate_recall/service.py` | `tests/test_gate_recall.py` |
| M5 | 流量特征换版与兜底 | 精确换算 v1(L/s) 与 v2(m3/h) 流量特征，用 Welford 标准化并提供目录兜底。 | `src/hydrogate/flow_feature_bridge/contracts.py`, `src/hydrogate/flow_feature_bridge/unit_adapter.py`, `src/hydrogate/flow_feature_bridge/service.py` | `tests/test_flow_feature_bridge.py` |
| M6 | 错峰配水综合打分 | 基于换版兼容特征与峰值削减收益排序推荐闸口。 | `src/hydrogate/irrigation_scorer/contracts.py`, `src/hydrogate/irrigation_scorer/peak_shaving.py`, `src/hydrogate/irrigation_scorer/service.py` | `tests/test_irrigation_scorer.py` |
| M7 | 配水凭据与特征版本锁 | 绑定特征 schema 版本号与目录世代，换版后拒绝陈旧缓存。 | `src/hydrogate/dispatch_voucher/contracts.py`, `src/hydrogate/dispatch_voucher/water_receipt.py`, `src/hydrogate/dispatch_voucher/service.py` | `tests/test_dispatch_voucher.py` |
| M8 | 流量计报警隔离与降级排序 | 报警即隔离读数并剔出候选，隔离读数不参与任何候选标准化；缺测整组回退标称未实测排序并校验当班需水；中断冻结降级快照、恢复沿用；复位冷却拒收报警前迟到数据。 | `src/hydrogate/meter_quarantine/contracts.py`, `src/hydrogate/meter_quarantine/service.py`, `src/hydrogate/meter_quarantine/quarantine_features.py` | `tests/test_meter_quarantine.py`, `tests/test_meter_quarantine_e2e.py` |

## 深度陷阱登记表

| 陷阱编号 | 业务边界与故障场景 | 处理位置 | 验证测试 |
| --- | --- | --- | --- |
| TRAP-10 | 多源读数采用主/辅不同计量单位时，统一换算至标准基准量纲并保留原始来源 | `src/hydrogate/flow_feature_bridge/unit_adapter.py` | `tests/test_flow_feature_bridge.py::TestSluiceGateTelemetry::test_unit_conversion_to_canonical` |
| TRAP-15 | 按采样时间与到达时间双时点过滤遥测读数，阻断晚到或未来读数泄漏进当前查询 | `src/hydrogate/flow_feature_bridge/unit_adapter.py` | `tests/test_flow_feature_bridge.py::TestSluiceGateTelemetry::test_point_in_time_excludes_future_ingested` |
| TRAP-17 | 实测读数缺失或跨版本未覆盖时回落目录基线值，并记录可追溯降级理由 | `src/hydrogate/flow_feature_bridge/unit_adapter.py` | `tests/test_flow_feature_bridge.py::TestSluiceGateTelemetry::test_missing_signal_fallback_to_baseline` |
| TRAP-19 | 禁售与授权有效窗口严格按左闭右开 [start, end) 判定，起止边界不误放也不误杀 | `src/hydrogate/water_right_gate/allocation_guard.py` | `tests/test_water_right_gate.py::TestSluiceGateRestriction::test_half_open_window_boundary` |
| TRAP-23 | 目录发布与回滚校验预期世代号（乐观锁），冲突返回冲突异常，回滚时世代继续单调递增 | `src/hydrogate/sluice_catalog/service.py` | `tests/test_sluice_catalog.py::TestSluiceGateCatalog::test_optimistic_lock_and_monotonic_restore` |
| TRAP-26 | 回执与审计快照经临时文件刷盘后原子替换写入，服务重启后可完整回读状态 | `src/hydrogate/dispatch_voucher/water_receipt.py` | `tests/test_dispatch_voucher.py::TestSluiceGateAudit::test_atomic_receipt_export_and_reload` |
| TRAP-32 | 双通道原始分数量纲差异放大数倍时，秩融合排序顺序保持稳定不失真 | `src/hydrogate/gate_recall/branch_matcher.py` | `tests/test_gate_recall.py::TestSluiceGateRecall::test_rrf_scale_invariance` |
| TRAP-35 | 回执绑定词典/目录/限制/遥测四维世代摘要，任一上游变更后沿用旧回执立即拦截 | `src/hydrogate/dispatch_voucher/service.py` | `tests/test_dispatch_voucher.py::TestSluiceGateAudit::test_stale_receipt_rejected_after_mutation` |
| TRAP-42 | 结合词条倒排与代码编码双路召回并采用倒数秩融合（RRF）生成稳定候选集 | `src/hydrogate/gate_recall/branch_matcher.py` | `tests/test_gate_recall.py::TestSluiceGateRecall::test_dual_channel_rrf_fusion` |
| TRAP-43 | 禁售/停权规则独立于目录快照持久化，目录回滚至旧世代后不会复活已禁售项 | `src/hydrogate/water_right_gate/service.py` | `tests/test_water_right_gate.py::TestSluiceGateRestriction::test_restriction_survives_catalog_restore` |
| TRAP-50 | 监测实验分组流量配比偏斜（SRM）及异常失败率，超阈值立即触发护栏告警与熔断 | `src/hydrogate/flow_feature_bridge/unit_adapter.py` | `tests/test_flow_feature_bridge.py::TestSluiceGateTelemetry::test_srm_guardrail_breach_detection` |
| TRAP-54 | 脏查询、空白字符或过期凭据进入请求链时优雅退化并返回清晰可观测状态，不崩溃 | `src/hydrogate/canal_intent/service.py` | `tests/test_canal_intent.py::TestSluiceGateLexicon::test_dirty_query_graceful_degradation` |
| TRAP-60 | 流量计报警即隔离：隔离读数在接入闸门拒收不落库，且物理排除出任何候选的 Welford 标准化均值/方差，bundle 与特征构建双重防御 | `src/hydrogate/meter_quarantine/service.py`, `src/hydrogate/meter_quarantine/quarantine_features.py`, `src/hydrogate/flow_feature_bridge/service.py` | `tests/test_meter_quarantine.py::TestMeterQuarantine::test_alarm_quarantines_reading_and_excludes_from_standardization` |
| TRAP-61 | 支渠可开闸不足时剔掉报警闸口可显式返回无可行方案（HYD_NO_FEASIBLE_GATE_AFTER_QUARANTINE），不静默给空方案 | `src/hydrogate/meter_quarantine/quarantine_features.py`, `src/hydrogate/irrigation_scorer/service.py` | `tests/test_meter_quarantine.py::TestMeterQuarantine::test_quarantined_gate_removed_from_candidates_no_feasible_plan` |
| TRAP-62 | 隔离或缺测导致整组回退目录标称流量降级排序，容量依据标记 nominal_unverified/未实测，并按当班需水给出容量与缺口结论 | `src/hydrogate/meter_quarantine/quarantine_features.py` | `tests/test_meter_quarantine.py::TestMeterQuarantine::test_degraded_ranking_uses_nominal_and_marks_unverified` |
| TRAP-63 | 服务中断期间拒绝新查询（HTTP 503），隔离期降级排序冻结为快照，恢复查询后同世代同支渠复用该快照继续签发凭据，世代漂移不误用 | `src/hydrogate/meter_quarantine/service.py`, `src/hydrogate/pipeline.py`, `src/hydrogate/http_app.py` | `tests/test_meter_quarantine.py::TestMeterQuarantine::test_outage_blocks_query_and_recover_reuses_frozen_snapshot`, `tests/test_meter_quarantine_e2e.py` |
| TRAP-64 | 流量计复位进入冷却：报警前采下的迟到数据按 stale_pre_reset 拒收，不能恢复实测排序；须等采样时刻严格晚于复位时刻的新样本达到阈值才恢复 normal | `src/hydrogate/meter_quarantine/service.py`, `src/hydrogate/flow_feature_bridge/service.py` | `tests/test_meter_quarantine.py::TestMeterQuarantine::test_reset_pending_rejects_late_pre_reset_data_and_awaits_fresh_sample` |
