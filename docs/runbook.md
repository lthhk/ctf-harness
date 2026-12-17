# 运行手册（Runbook）

面向本地研究部署。每一节都是可以直接执行的命令。

## 0. 前置检查

```bash
cd ctf-harness
python3 -V                       # 需要 3.11+
python3 -m pytest -q             # 全绿再继续
```

依赖未安装时：

```bash
python3 -m pip install -e ".[dev,web]" --break-system-packages
```

前端：

```bash
cd web && npm install && npm run build
```

## 1. 首次准备：导入历史真实运行

历史目录 `runs/` 是只读来源。导入按运行清单里的 `backend_name` 判定来源：
真实模型记录进入正式库，Mock 记录排除，缺终态的记录只写诊断。

```bash
ctf-harness import-legacy --dry-run
```

预期：`real_model to_import=2 unchanged=0 events=110`，`missing_terminal=2`，
`test_excluded=85 unconfirmed=0`。

正式导入并确认幂等：

```bash
ctf-harness import-legacy
ctf-harness import-legacy        # 再跑一次应全部 unchanged
```

诊断文件在 `var/runtime/import-diagnostics/`。

## 2. 离线演练（不需要密钥）

```bash
ctf-harness solve challs/rsa-basic --mock
```

Mock 运行只写 `var/test/`，不出现在 `GET /api/v1/runs` 里，也不计入评测的真实成绩。

## 3. 真实模型运行

```bash
export LLM_BASE_URL=https://your-endpoint/v1
export LLM_API_KEY=...
export LLM_MODEL=Qwen/Qwen3-14B

ctf-harness solve challs/rsa-basic --model qwen3-14b
```

运行结束后：

```bash
ctf-harness runs --limit 20
cat var/runs/<run_id>/report.md
```

报告分三段记录：运行终态、验收状态、轨迹状态。`FORMAT_VALID` 只是格式匹配，
不是成功；`UNAVAILABLE` 表示没有可用验收器。

## 4. Web 工作台

```bash
ctf-harness serve --host 127.0.0.1 --port 8765
```

打开 `http://127.0.0.1:8765`。后端地址在 `config/console.yaml`：

```yaml
api: {host: 127.0.0.1, port: 8765}
storage: {formal_db: var/runtime/harness.sqlite3, test_db: var/test/harness.sqlite3}
sse: {poll_interval_s: 0.5, heartbeat_s: 15}
pagination: {default_page_size: 50, max_page_size: 500}
```

前端没构建时后端仍然可用（API 正常），只是没有页面：先在 `web/` 执行 `npm run build`。

## 5. 远程授权题目

默认全部关闭，需要三个显式开关：

```bash
ctf-harness solve challs/remote-web \
  --network-profile authorized_remote \
  --allow-target https://authorized.example \
  --enable-submission
```

`CTFD_TOKEN` 只在控制侧环境变量里，不要写进题目目录或模型上下文。

## 6. 评测

```bash
ctf-harness eval --suite eval/smoke --mock
```

指标从仓库计算，Mock 结果单独列在 `non_real_runs`，不混入真实成绩。
真实批次通过 API 或服务创建后，用 `GET /api/v1/evaluations` 查看。

## 7. 经验归档

```bash
ctf-harness experience archive <run_id>
```

只归档真实模型且自主的运行；Mock 与人工辅助运行会被拒绝。产物在
`indexes/experience_corpus/<run_id>.json`。

## 8. 异常处理

| 现象 | 原因 | 处理 |
|---|---|---|
| 运行停在 `CREATED` 且没有事件 | 启动阶段失败 | 看 `var/runtime/import-diagnostics/` 或服务日志；启动失败会记为 `FAILED` |
| 运行停在 `INTERRUPTED` | 进程异常退出 | 重跑生成新的 Run ID；旧 Run 保留终态与最后已知状态 |
| `503 model_not_configured` | 没有配置真实模型 | 配置 `LLM_BASE_URL` / `LLM_API_KEY`；界面会禁用创建按钮 |
| `409 conflict` | 运行已到终态或已在执行 | 查看 `GET /api/v1/runs/{id}` |
| `404 task not found` | 任务未登记 | 先 `ctf-harness register-task <dir>` |
| 上下文超限 | 估算与真实 tokenizer 有偏差 | 触发软上限时会自动压缩并重试一次；仍失败则记 `context_overflow` |
| 验收被拒 | 候选不正确或格式不符 | 反馈只包含格式与次数，不含标准答案；换思路后重新提交 |

## 9. 数据与备份

正式库是 `var/runtime/harness.sqlite3`（WAL 模式）。备份时连同 `-wal` / `-shm` 一起复制，
或先执行：

```bash
sqlite3 var/runtime/harness.sqlite3 ".backup backup/harness.sqlite3"
```

导出单次运行为兼容目录：

```bash
ctf-harness export <run_id> --out runs
```

## 10. 不在本地做的事

- 不在未授权环境中运行远程任务。
- 不对不可信题目启用 `local-subprocess` 后端。
- 不把 `validators/*.flag.json`、`CTFD_TOKEN`、`LLM_API_KEY` 提交进仓库。
- 不用 Mock 结果冒充真实模型成绩。
