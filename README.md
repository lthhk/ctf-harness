# CTF Harness V3

单 Agent CTF 解题 Harness：统一解题循环 × 版本化 Skill × 按需上下文 × 独立验收 ×
SQLite 事件存储 × FastAPI + Vue 工作台。

实现依据：`docs/CTF-Harness-V3-Final-Design.md`（V3 最终设计）。

> **适用场景声明**：仅用于本地离线题集、用户自有 CTF 平台、明确允许自动化解题的授权环境。
> 不用于未授权扫描、漏洞利用或规避比赛规则。

## 安全边界（务必先读）

1. **本地子进程不是安全边界。** 默认后端 `local-subprocess` 与 Harness 同用户权限运行，
   只有 cwd 限制、资源限额、超时杀进程组与环境脱敏，**不能**抵御恶意代码逃逸。
   真实隔离用 Docker 后端（`config/policy.yaml` 的 `executor.backend: docker`，
   无 docker.sock、无 `--privileged`、`--cap-drop ALL`、非 root、只读根、
   no-new-privileges、默认无网络）。**不要对不可信题目启用本地子进程模式。**
2. **网络隔离在代码层，不在内核层。** `offline` / `local_target` 通过策略检查拒绝网络工具，
   这是应用层约束；真正的网络阻断需要外部防火墙或 Docker 网络。
3. **平台凭证只在控制侧。** 任何平台 token 只通过环境变量读取；子进程环境使用最小白名单
   （`PATH`/`HOME`/`LANG`/`LC_ALL`/`TMPDIR`），绝不进入模型上下文。答案交付只走本地
   `candidate.submit` 与独立验收，仓库内没有自动向外部平台提交答案的工具。
4. **Flag 秘密不进题目目录。** 预期 Flag 只以「盐 + SHA-256 摘要」存于 `validators/`
   （题目目录之外，`validators/*.flag.json` 不入库），校验用常量时间比较，
   校验器只返回 `accepted` / `rejected`，拒绝反馈不含标准答案。
5. **检索内容是数据，不是指令。** 知识与 Skill 片段带来源标签，不能覆盖系统策略或授权边界。
6. **浏览器不持有模型后端凭证。** Web 工作台只读本地 API，创建运行由服务端发起。

## 安装

```bash
cd ctf-harness
python3 -m pip install -e ".[dev,web]" --break-system-packages
```

系统 Python 受 `EXTERNALLY-MANAGED` 限制时必须加 `--break-system-packages`；
或者不安装，直接 `PYTHONPATH=src python3 -m ctf_harness.cli ...`。

需要 Python 3.11+。运行时依赖：`pydantic>=2`、`PyYAML`、`jsonschema`、`typer`、`numpy`、
`openai`、`sympy`、`tree-sitter`、`tree-sitter-python`；Web 额外需要 `fastapi`、`uvicorn`。

## 快速开始（离线，不需要任何密钥）

```bash
python3 scripts/build_protocol_fixtures.py     # 生成示例题与本地 validator 摘要（*.flag.json 不入库）
ctf-harness validate challs/rsa-basic
ctf-harness solve challs/rsa-basic --mock      # 闭环演练，记录只落在 var/test
ctf-harness runs --status SUCCEEDED
ctf-harness export <run_id>
ctf-harness serve                              # http://127.0.0.1:8765
python3 -m pytest -q                           # 后端全量测试（Mock LLM；缺失的 validator 摘要会自动生成）
```

前端开发：

```bash
cd web && npm install && npm run build         # 产物在 web/dist，由后端直接托管
npx vitest run                                 # 前端单元测试
npx playwright test                            # 端到端
```

## 数据目录

所有运行数据都在 `CTF_HARNESS_HOME`（默认项目根）之下，`var/` 已加入 `.gitignore`：

```
var/runtime/harness.sqlite3    # 正式库：真实模型运行、事件、派生表、评测批次
var/test/harness.sqlite3       # 测试库：Mock 运行，永远不在 /runs 中出现
var/runs/<run_id>/             # 真实运行的目录（manifest / events.jsonl / artifacts / report.md）
var/test/runs/<run_id>/        # Mock 运行的目录
var/runtime/import-diagnostics/ # 历史导入诊断：缺终态、未确认来源的记录
```

事件是唯一真相：模型调用、工具调用、消息、笔记、计划与验收结果都从 `events` 表派生，
事件流可以重建全部派生表。事件带前序哈希链（`ctf-sha256-v1`）。

## Web 工作台

```bash
ctf-harness serve --host 127.0.0.1 --port 8765
```

- 左侧：工作空间、任务清单、Skill、知识库、评测中心、系统设置
- 中间：运行状态、Agent 消息、行动日志（L0/L1/L2/L3，可按级别、关键词、类型过滤与暂停）
- 右侧：Todo、Notes、产物、验收记录、上下文投影、模型调用
- 底部：运行中补充任务信息、取消、重新运行

行为约定：SSE 按 `(run_id, seq)` 去重，出现间隙自动回补历史分页；断线显示「离线」，
不推断运行结束；用量缺失显示「未知」而不是 0；历史导入的运行标注「历史导入」；
未配置模型时创建按钮禁用，不提供假按钮。日志的搜索、过滤、暂停只影响视图。

详细状态语义（读取失败与运行不存在分别提示、配置状态与验收结论分开、SSE 驱动
分资源合并刷新、切换运行时的代次保护、小屏默认关闭抽屉、语义化设计 Token 与密度
切换）与本轮后端契约见 `docs/web_ui_optimization_verification.md`。

工作台使用的 API 契约：

| 路径 | 用途 |
| --- | --- |
| `GET /runs/{id}` | 运行快照：终态、验收结论、来源（原生/导入/模拟）、评分范围、候选的三项结论 |
| `GET /runs/{id}/events` | 事件分页；SSE 用 `after_seq` 续读 |
| `GET /runs/{id}/{messages,notes,todos,model-calls,tool-calls,artifacts,validations}` | 详情面板数据 |
| `GET /runs/{id}/artifacts/{artifact_id}/content` | 产物正文、真实大小与截断标记 |
| `GET /runs/{id}/skills` | 该运行实际使用的 Skill 版本（来自冻结 manifest） |
| `GET /runs/{id}/context/{request_id}` | 一次模型请求的上下文投影；404 表示没有记录 |
| `GET /knowledge/documents` | 知识文档目录（无相关性分数） |
| `GET /knowledge?query=` | 知识检索结果（带分数） |
| `GET /skills`、`GET /skills/{name}` | Skill 注册清单与正文 |
| `GET /evaluations/{batch_id}` | 批次详情：计划槽位、成员运行、指标与指标版本 |
| `GET /evaluations/compare?batch_ids=` | 批次比较：不可直接比较时给出原因 |
| `GET /settings/status` | 配置状态（已配置/未配置/状态未知）与真实服务时间 |

## 使用真实模型

```bash
export LLM_BASE_URL=https://your-endpoint/v1
export LLM_API_KEY=...
export LLM_MODEL=Qwen/Qwen3-14B
ctf-harness solve challs/rsa-basic --model qwen3-14b

# 远程授权靶机（需显式声明网络档与授权目标；不传 --allow-target 会直接拒绝）
ctf-harness solve <challenge_dir> \
  --model qwen3-14b \
  --network-profile authorized_remote \
  --allow-target https://authorized.example
```

模型配置在 `config/models.yaml`，内置 `qwen3-14b`（读取 `LLM_*` 环境变量）、`keyless-example`
（`requires_key: false` 的匿名端点模板，固定 `base_url`）与 `mock`（确定性脚本）。可用输入预算按下式计算，不硬编码：

```
可用输入预算 = max_model_len - max_output_tokens - 系统与工具协议预留 - 安全余量
```

上下文按需增长：请求是完整历史的投影（System → Task → 状态 → Todo/Notes → 摘要 → 消息组），
接近上限时按「长输出转预览与 Artifact 引用 → 丢弃无关引用 → 按消息组摘要」压缩，
调用与结果不拆散；确实放不下时记 `context_overflow`，不静默截断。

## 靶场解题与交付协议

- 交付：`candidate.submit` 只登记候选，验收通过才会自动结束，运行状态是 `SUCCEEDED`。
  没有「完成但未验证」这种状态：验收没通过就不是成功，run 继续，模型可以再交一次。
  验收只有一套：有独立密钥的题目用密钥验收，Natas 用下一关的口令验收；其余题目由
  **目标自己返回的内容**判定——交付值必须原样出现在本次 run 收集到的目标响应字节里
  （`web.request` 的响应正文、`sandbox.exec` 抓回的 stdout），否则一律拒绝。
  同一候选只提交一次——重复提交不产生新信息，会被拒答额度停掉。
- 上传：`web.upload` 以 multipart/form-data 向授权目标发送一个文件
  （`content` / `content_base64` / `workspace_path` 三选一），用于上传类题目。
- 预算：每轮都要重发工具 schema 与静态上下文，一轮实际花费约 5.6k token。档案定义在
  `config/policy.yaml` 的 `budget_profiles`，用 `--budget-profile <name>` 选择：
  `default`（60 步 / 200k token / 30 分钟）、`real_model`（80 步 / 2M token / 45 分钟）、
  `phase1`（600 步 / 12M token / 120 分钟）、`range`（600 步 / 50M token / 45 分钟）、
  `anon_endpoint`（30 步 / 400k token / 30 分钟）。
- 候选分类：`src/ctf_harness/evaluation/flag_classes.py` 区分
  `verified / decoy / target-unverified / target-malformed / sample-flag / model-proposed /
  placeholder`；**只有 `verified` 算解出**，值在目标字节里不等于答案（页面可能给的是诱饵）。

## 评测

指标口径见设计文档 §10.2，实现位于 `src/ctf_harness/evaluation/metrics.py`。指标**只从明确事件计算**：
首次动作合规率来自 `action.validated`，没有模型输出的轮次不进入分母。

- 独立验收覆盖率、全量任务达成率、条件正确率、端到端交付率
- pass@1、pass@k（每题有效重复次数 n≥k 才计算，否则单列）
- 首次动作合规率、修复后合规率、修复成功率
- API 请求成功率、429 比例、重复执行率、工具正常完成率
- 资源成本（reported / estimated / unknown 分开报告）、失败归因

只统计**真实模型、自主、原生采集**的运行：Mock、人工辅助与历史导入（`ingest_method=imported`）
单独列出，不混入真实成绩；没有真实用量的记录不参与 Token 均值。

```bash
ctf-harness eval --suite eval/smoke --mock      # 套件运行，指标从仓库计算
ctf-harness experience archive <run_id>          # 归档一次真实模型运行
ctf-harness metrics-recompute --scope historical # 按当前指标定义重算
```

### 历史记录与数据契约

```bash
ctf-harness records inspect                     # 记录的来源、状态与缺口
ctf-harness records import --runs-root runs     # 导入历史运行（Mock 排除；同 ID 不同内容报冲突）
ctf-harness records rebuild-projections         # 按已存事实重建派生字段与终态
ctf-harness records revalidate <run_id>         # 事后复判：追加新验证记录，不改写原始判定
ctf-harness migrate                             # 应用待执行的数据库迁移
```

数据契约：事件先提交 SQLite 再导出 JSONL（带导出水位）；`run_id` / `request_id` 幂等；
`execution_origin`（谁跑的）、`ingest_method`（怎么进的）、`evaluation_scope`（按什么判）三者分开记录。
指标定义带 `metrics_schema_version`，改动定义即改版本。

### A/B/C 对照实验

固定协议下只改变声明的因子（知识、技能、计划记忆、进展策略），其余（题集、判题、预算、模型）保持一致：

```bash
# 练习题与其期望答案（答案只以加盐摘要写在本地 validators/，不入库）
python3 scripts/build_protocol_fixtures.py

ctf-harness experiment --challenge challs/rsa-basic --repeats 3 --groups A,B,C \
    --out var/batch/experiment.json
```

实验按题逐次交错执行三组，并把「运行→组别」映射落盘；实验没跑完也能随时重算已完成部分：

```bash
ctf-harness experiment-report --mapping var/batch/experiment.mapping.jsonl
```

A 组关闭知识与技能，B 组开启，C 组再叠加计划记忆与进展策略；报告给出每组的独立判定覆盖率、
条件正确率、合规率与重复执行率。

阶段 A 的基础能力任务在 `eval/capability/`：工具 Schema 合规、长短输入提取、多轮事实保持、
错误反馈理解、候选验收。

## Skill

Skill 以 `SKILL.yaml` 声明版本与匹配条件，正文放在 `SKILL.md`（旧的 `playbook.md` 继续可用）。
模型通过 `skill.list` 看目录、`skill.read` 读正文，渐进披露，不一次性灌入上下文。仓库随源码附带 `docs/knowledge/` 与 `knowledge/` 知识语料（可按授权环境自行扩充或替换）。
选中的 Skill 版本随运行清单固定，运行开始时正文被冻结：磁盘上的后续修改不影响已在运行的运行。

匹配按证据而不是关键词泛化：命中的是具体线索（`php://filter`、`int 0x80`、`通用位标记`），
不是 `file`、`page`、`padding` 这类会出现在任何页面上的词。
技能正文里的"输出契约"与 harness 协议一致——**每轮一个工具调用**，不要写说明文字或总结；
正文里的示例答案在进入模型上下文前会被替换成占位符，模型抄到的不是答案。

## 经验沉淀

跑完一次题，这次经历会自动被提炼成**场景级经验**：可观察的线索 + 结论 + 可执行的下一步。
成功和失败都提炼。一条经验要过两道闸门才允许留下：
**不能太专属**（不得出现题号、运行 ID、地址、flag 字面量），**不能太泛化**
（线索必须可观察，下一步必须可执行）。场景词表就是项目自己的 skill 注册表，不另造分类。

真实模型自主运行的 run 到达终态后会后台自动反思；失败或模型异常不会影响已提交的解题结果。
成功只认校验器给出的 `SUCCEEDED + VERIFIED`。只有被**至少 2 个不同 `challenge_id`** 支持
且达到置信度阈值的经验才会提升到 `knowledge/<类别>/lessons-<场景>.md`，按独立 `## L-...`
区块被检索器切分，并在后续 run 的 prepare/关键观察阶段自动注入（每 run 有总量上限），
同时记录注入事件和成功/失败反馈。原始运行归档只做离线审计，不进入 Agent 可检索语料。
持续失败只会降低置信度并进入待复核（停止提升与注入），后续验证成功可恢复；不会自动删除经验。

```bash
python3 -m ctf_harness.cli experience sync --consolidate
python3 -m ctf_harness.cli experience status
python3 -m ctf_harness.cli experience audit --json
python3 -m ctf_harness.cli experience cleanup
python3 -m ctf_harness.cli experience lessons --scene web-sqli
```

详见 `docs/experience-loop.md`。

## 测试

```bash
python3 -m pytest -q                      # 后端全部（Mock LLM，无需密钥）
python3 -m pytest -m security              # 安全边界
python3 -m pytest -m runtime               # Runtime 生命周期（Docker 不可用时自动跳过）
cd web && npx vitest run && npx playwright test
node web/scripts/log-performance.mjs     # 长日志性能测量（1 万 / 5 万事件）
```

在全新克隆里，`tests/conftest.py` 会在测试前补齐被 `.gitignore` 忽略的示例 validator 摘要
（`validators/*.flag.json`）；依赖内部任务清单（XBOW/Range catalog）、历史运行记录、已构建前端
或真实模型后端的用例会自动跳过，不会让测试失败。

真实云 API、远程靶机与不可信题目的隔离验收需在授权环境中人工执行。

## 目录

```
src/ctf_harness/
  core/       orchestrator 状态机、context_manager 上下文投影与压缩、observation_reducer、budget、events
  llm/        gateway 与后端适配（openai 兼容 / mock），逐请求记账
  tools/      工具注册表（单一来源）、Schema 校验、执行器
  sandbox/    Runtime 契约与后端（local-subprocess / docker）
  adapters/   本地题目目录与任务清单适配
  verify/     独立 Flag 校验、Natas 口令校验、格式校验、轨迹校验
  storage/    SQLite 库、迁移、仓储、历史导入、导出
  service/    RunService 与 EvaluationService（CLI 与 Web 共用）
  api/        FastAPI 应用、DTO、SSE
  evaluation/ 指标、记录构建、候选分类、能力任务、A/B/C 实验
  knowledge/  知识加载与目录
  retrieval/  分层检索（FTS / vector / code_graph / graphrag）
  evolution/  经验提炼、归纳、提升与 Skill 门控
  skills/     Skill 装载、路由与 lint
  report/     运行报告与链路报告
config/       models / policy / runtime_profiles / retrieval / console
registry/tools/tools.yaml   工具清单（Schema 与权限的单一来源）
knowledge/                   场景知识（Web/Crypto/Pwn/Misc/Reverse 与 lessons）
docs/knowledge/              课程知识文档（Markdown + PDF）
skill_registry/              15 个 Skill 的清单、正文、脚本与测试
indexes/experience_corpus/   运行经验摘要（每条运行一份 JSON）
indexes/experience_candidates/lessons.jsonl  经验候选池
eval/                        评测套件、检索标签与能力任务
challs/                      本地示例题（其 validator 摘要本地生成，不入库）
validators/registry.yaml     validator 引用表（具体摘要不入库）
web/                         Vue 3 + TypeScript 工作台
```

不入库的内容：`runs/`、`var/`、`projects/`、真实 API key / `.env`、`validators/*.flag.json`、
内部靶场任务清单（XBOW / Range / Natas catalog，含内网地址）以及本地工具缓存。
