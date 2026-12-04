# 灌区闸门错峰配水特征换版接口与数据契约规范

## 1. 服务定位

- **包名**：`hydrogate`
- **使用角色**：灌区水情调度工程师
- **主业务对象**：支渠错峰轮灌时段推荐请求
- **主业务结果**：兼容流量单位换版与缺测兜底的闸门配水方案
- **核心指标字段**：`flow_rate_m3h`（标准单位 `m3/h`，兼容辅助单位 `L/s`，换算倍率 `3.6`）
- **业务分区字段**：`canal_branch`

## 2. SQLite WAL 数据表清单

| 表名 | 角色 | 主键 / 唯一约束 |
| --- | --- | --- |
| `hyd_edition_ledger` | 四维世代台账（lexicon/catalog/restriction/telemetry） | `PRIMARY KEY (hyd_domain_slot)` |
| `hyd_lexicon_rules` | 词典映射与生效时间窗规则 | `PRIMARY KEY (hyd_rule_id)` |
| `hyd_active_sluices` | 在线主目录记录 | `PRIMARY KEY (sluice_id)` |
| `hyd_staged_sluices` | 暂存待发布批次（坏行已隔离） | `PRIMARY KEY (hyd_batch_id, sluice_id)` |
| `hyd_catalog_snapshots` | 历史目录世代全量快照 | `PRIMARY KEY (hyd_generation)` |
| `hyd_restriction_rules` | 禁售/停权独立约束表（不随目录回滚覆盖） | `PRIMARY KEY (sluice_id, hyd_win_start)` |
| `hyd_telemetry_feed` | 双时点（采样/到达）遥测与实验观测流水 | 索引 `(sluice_id, hyd_sampled_at)` |
| `hyd_issued_receipts` | 已签发回执与四维世代摘要台账 | `PRIMARY KEY (hyd_receipt_id)` |
| `hyd_runtime_state` | 授权凭据、Schema 版本与熔断开关状态 | `PRIMARY KEY (hyd_state_key)` |
| `hyd_meter_quarantine` | 流量计报警隔离生命周期（normal/isolated/reset_pending、报警与复位时刻、复位后采样计数） | `PRIMARY KEY (sluice_id)` |
| `hyd_outage_state` | 查询服务中断/恢复标志 | `PRIMARY KEY (hyd_state_key)` |
| `hyd_degraded_snapshots` | 隔离/中断期间冻结的降级排序快照，恢复后沿用签发凭据 | `PRIMARY KEY (hyd_snapshot_id)` |

## 3. HTTP API 端点与状态码

- `GET /healthz` → `200 OK`：返回 WAL 模式、各表计数、四维世代与熔断状态。
- `GET /routes` → `200 OK`：返回全部已注册路由清单。
- `GET /api/v1/editions` → `200 OK`：返回当前四维世代号与有效 Schema。
- `GET|POST /api/v1/sluices` → `200 OK`：执行主查询，返回 `sluice_plans`、词典解析、可见性决策、召回轨迹、遥测摘要及绑定世代的 `receipt`。
- `POST /api/v1/lexicon` → `200 OK` / `400 Bad Request`：写入或更新词典规则并递增 `lexicon` 世代。
- `POST /api/v1/catalog/stage` → `200 OK`：校验待发布批次，合法行写入暂存表，非法行原样返回至 `rejected`。
- `POST /api/v1/catalog/publish` → `200 OK` / `409 Conflict`：校验 `expected_generation` 乐观锁后签发新世代。
- `POST /api/v1/catalog/restore` → `200 OK` / `409 Conflict`：按历史快照恢复主目录并继续递增目录世代号，保留独立禁售约束。
- `POST /api/v1/restrictions` / `POST /api/v1/grants` / `POST /api/v1/telemetry` → `200 OK`：分别推进 `restriction` / `telemetry` 世代。
- `GET /api/v1/receipts/<receipt_id>` → `200 OK`（有效） / `409 Conflict`（世代已漂移） / `404 Not Found`。
- `POST /api/v1/receipts/<receipt_id>/feedback` → `200 OK` / `409 Conflict`（陈旧回执拦截）。
- `POST /api/v1/meters/alarm` → `200 OK`：流量计报警立即隔离，隔离读数后续接入被拒收。
- `POST /api/v1/meters/reset` → `200 OK` / `400 Bad Request`：流量计复位进入冷却，等待复位后新采样。
- `GET /api/v1/meters` → `200 OK`：返回全部流量计隔离生命周期状态与实测就绪标志。
- `POST /api/v1/query-outage/begin` / `POST /api/v1/query-outage/recover` → `200 OK`：置位/解除查询中断；中断期 `GET|POST /api/v1/sluices` 返回 `503 Service Unavailable`。
- `GET /api/v1/degraded-snapshots` → `200 OK`：查看隔离期冻结的降级排序快照（可按 `canal_branch` 过滤）。
- `GET|POST /api/v1/sluices` 增加 `shift_demand_m3h`（当班需水，m3/h）与 `canal_branch` 参数；响应增加 `ranking_mode`（measured/degraded）、`feasibility`（容量、缺口、`capacity_basis`、`capacity_verified`）、`quarantine_decisions` 与 `degraded_snapshot` 字段。

## 4. CLI 子命令约定

- `python3 -m hydrogate init-db [--force]`：建表并幂等装载 `sample_data/baseline_seed.json`。
- `python3 -m hydrogate status`：打印当前数据库状态与四维世代。
- `python3 -m hydrogate plan-sluices --query "..." [--at ...] [--zone ...]`：执行单次查询并输出结构化 JSON。
- `python3 -m hydrogate demo-dirty`：一键演示脏查询退化、零结果轨迹与坏行隔离。
- `python3 -m hydrogate stage / publish / restore / verify-receipt / feedback`：直接从终端验证目录发布、回滚与回执防漂移。
- `python3 -m hydrogate meter-alarm --sluice-id ... [--min-samples N]` / `meter-reset` / `meter-status`：流量计报警隔离、复位冷却与状态查询。
- `python3 -m hydrogate outage-begin / outage-recover / degraded-snapshots`：查询服务中断/恢复与降级快照核对。
- `plan-sluices` 增加 `--shift-demand`（当班需水 m3/h），用于标称/实测容量可行性校验。
