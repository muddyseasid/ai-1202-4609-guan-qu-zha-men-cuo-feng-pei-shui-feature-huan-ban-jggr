# 灌区闸门错峰配水特征换版运行与验收手册

## 1. 本地直接运行（零装包）

```bash
PYTHONPATH=src python3 -m hydrogate init-db --force
PYTHONPATH=src python3 -m hydrogate status
PYTHONPATH=src python3 -m hydrogate plan-sluices --query "东干夜灌闸 错峰" --at "2026-12-02T10:00:00Z"
PYTHONPATH=src python3 -m hydrogate demo-dirty
```

## 2. 本地测试验证

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
pytest -q
```

## 3. 容器化启动与重启持久化检查

```bash
docker compose up -d --build
curl -s http://127.0.0.1:18248/healthz
curl -s http://127.0.0.1:18248/routes
docker compose restart
curl -s http://127.0.0.1:18248/api/v1/editions
docker compose down -v --remove-orphans
```

## 4. 常见问题排查

- **409 冲突（目录发布或回滚失败）**：先请求 `GET /api/v1/editions` 获取最新 `catalog` 世代号，再填入 `expected_generation`。
- **409 陈旧回执（反馈被拒）**：词典、目录、禁售约束或遥测读数之一发生过更新，需重新调用 `/api/v1/sluices` 获取新回执。
- **SQLite 路径覆盖**：通过环境变量 `HYDROGATE_DB_PATH` 或命令行 `--db` 指定独立数据文件路径。

## 5. 流量计报警隔离与降级排序演练（M8）

```bash
# 报警隔离：HYD-901 隔离后读数拒收，不参与任何候选标准化
PYTHONPATH=src python3 -m hydrogate meter-alarm --sluice-id HYD-901 --at "2026-12-02T09:00:00Z"
PYTHONPATH=src python3 -m hydrogate meter-status

# 隔离下查询：回退标称未实测降级排序，并按当班需水校验容量与缺口
PYTHONPATH=src python3 -m hydrogate plan-sluices --query "东干夜灌闸 错峰" \
  --at "2026-12-02T10:00:00Z" --zone "东干渠" --shift-demand 300

# 服务中断（查询返回 503）与恢复（沿用隔离期冻结的降级快照签发凭据）
PYTHONPATH=src python3 -m hydrogate outage-begin --at "2026-12-02T10:05:00Z"
PYTHONPATH=src python3 -m hydrogate outage-recover --at "2026-12-02T10:30:00Z"
PYTHONPATH=src python3 -m hydrogate degraded-snapshots --canal-branch "东干渠"

# 复位冷却：报警前迟到数据拒收，须等复位后新采样到账才恢复实测排序
PYTHONPATH=src python3 -m hydrogate meter-reset --sluice-id HYD-901 --at "2026-12-02T10:40:00Z"
```

- **`HYD_QUERY_OUTAGE`（HTTP 503）**：查询服务处于中断期，先 `outage-recover` 再查询；恢复后自动复用同世代同支渠冻结快照。
- **`HYD_NO_FEASIBLE_GATE_AFTER_QUARANTINE`**：支渠可开闸剔掉报警闸口后已无候选，需人工介入或调整轮灌分组。
- **`HYD_SHIFT_DEMAND_UNMET`**：标称/实测容量不足以覆盖当班需水，响应 `feasibility.shortfall_m3h` 给出具体缺口。
- **复位后迟迟不恢复实测**：检查 `meter-status` 的 `post_reset_samples` 是否达到 `min_required_samples`，且新读数 `sampled_at` 必须严格晚于 `reset_at`。
