> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 灌区闸门错峰配水特征换版（`hydrogate`）

面向**灌区水情调度工程师**的纯 Python 3.11 标准库后端服务，围绕**支渠错峰轮灌时段推荐请求**提供在线检索、目录暂存发布与回滚、禁售与窗口校验、双时点遥测兼容及回执审计能力，最终输出**兼容流量单位换版与缺测兜底的闸门配水方案**。

## 核心特性

- **零第三方依赖**：全程仅使用 Python 3.11 标准库（`sqlite3`、`http.server.ThreadingHTTPServer`、`dataclasses`、`argparse`、`unittest`），无需联网装包。
- **持久化状态与版本传播**：内置 SQLite WAL 账本与原子 JSON 回执导出，维护 `lexicon`、`catalog`、`restriction`、`telemetry` 四维世代号。
- **双形态交互**：提供结构化 CLI 子命令与 JSON HTTP API，内置 `sample_data/baseline_seed.json` 与 `sample_data/dirty_scenario.json`。

## 模块结构

- **M1 `canal_intent`（支渠闸口名称规范）**：解析灌区支渠别名与轮灌时段并记录原始文本偏移。
- **M2 `sluice_catalog`（闸门台账版本签发）**：隔离坏行参数并支持乐观锁增量发布与撤单回滚。
- **M3 `water_right_gate`（水权配额与维修禁启）**：按半开轮灌窗口与检修停水指令硬性拦截禁用闸口。
- **M4 `gate_recall`（支渠拓扑与需求召回）**：结合支渠倒排与需水曲线通道进行秩融合召回。
- **M5 `flow_feature_bridge`（流量特征换版与兜底）**：精确换算 v1(L/s) 与 v2(m3/h) 流量特征，用 Welford 标准化并提供目录兜底。
- **M6 `irrigation_scorer`（错峰配水综合打分）**：基于换版兼容特征与峰值削减收益排序推荐闸口。
- **M7 `dispatch_voucher`（配水凭据与特征版本锁）**：绑定特征 schema 版本号与目录世代，换版后拒绝陈旧缓存。
- **M8 `meter_quarantine`（流量计报警隔离与降级排序）**：报警即隔离读数并剔出候选，隔离读数不参与任何候选标准化；缺测整组回退标称未实测排序并校验当班需水；中断冻结降级快照、恢复沿用签发；复位冷却拒收报警前迟到数据，等待新采样到账。

## 快速开始

```bash
# 1. 初始化数据并检查状态
PYTHONPATH=src python3 -m hydrogate init-db
PYTHONPATH=src python3 -m hydrogate status

# 2. 执行常规查询与脏数据退化演示
PYTHONPATH=src python3 -m hydrogate plan-sluices --query "东干夜灌闸 错峰" --at "2026-12-02T10:00:00Z"
PYTHONPATH=src python3 -m hydrogate demo-dirty

# 3. 启动 HTTP 服务（默认端口 18248）
PYTHONPATH=src python3 -m hydrogate serve --host 0.0.0.0 --port 18248
```

## 运行测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
pytest -q
```

## Docker Compose 部署

```bash
docker compose up -d --build
curl -s http://127.0.0.1:18248/healthz
```

更多契约与运维细节请参阅 `docs/SPEC.md`、`docs/DEPTH.md` 与 `docs/RUNBOOK.md`。
