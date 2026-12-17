# CTF Harness V3.0 最终设计方案

**定位：Empowerment-First Agent Harness（能力赋能优先）**  
**主要模型：Qwen/Qwen3-14B**  
**基线：上传的 `ctf-harness.zip`（0.1.0）、V2.2 真实运行设计及历次架构讨论**  
**交付性质：工程实施设计，非已实现功能说明；本版替代 V2.0–V2.2 方案。**

## 1. 建设目标与总体决策

### 1.1 目标

面向明确授权的 CTF 训练环境，构建轻量、可扩展、可观测的单 Agent Harness，使 Qwen3-14B 能够自主理解任务、组织计划、使用通用工具、阅读环境反馈、获取领域知识、调整策略并形成可独立验收的交付物。系统统一支持 CLI、Web 工作台及批量实验；通过真实模型运行与消融实验不断改善 Harness，而不是以组件数量衡量先进性。

建设目标分为三个层次：基础任务与人机协作；有固定预算的独立任务实验；复杂长程场景的能力研究。Natas、XBOW 和 Range 是不同阶段的应用对象，不预设任何一类题目的通过率。第一版交付重点是通用运行机制和可测量的模型适配，而不是覆盖所有题型的特定解法。

### 1.2 核心设计原则

1. **轻量核心**：一个 Agent Loop、一个任务状态源、一套工具接口；避免重复的 Planner、Controller 和 Agent 实现。
2. **能力赋能**：模型保持局部与全局计划的自主性，Harness 提供信息组织、笔记、知识、环境及反馈。
3. **低认知开销**：模型只需要理解任务、工具与当前信息；后台自动记录事件、预算、证据关联和执行元数据。
4. **自然探索**：计划可修改，知识可按需获取，重复动作可以合理发生；不设置基于题型关键词的强制执行顺序。
5. **真实结果**：独立验证决定成功；Mock 仅进入测试目录与测试报告，不能出现在正式 Run、能力评测和经验资产中。
6. **增量实施**：现有 Python 工程继续演进。先修复真实运行暴露的问题，边开发边做实际模型实验，再扩展高级机制。

### 1.3 最终技术选型

| 层次 | 选型 | 决策理由 |
|---|---|---|
| 推理 | 现有 Gateway + OpenAI-compatible backend | 保留已有 Qwen 接入路径，后端差异由适配器处理 |
| Agent | Python 单 Agent 循环 | 低复杂度、便于测试和调试 |
| 数据模型 | Pydantic | 复用项目现有模型 |
| 工具与产物 | 现有 Registry、Workspace、Artifact Store、Runtime 接口 | 不重建工具框架 |
| 知识 | 现有 FTS5 + Skill 目录 | 优先复用词法索引，高级检索按实验启用 |
| 持久化 | SQLite WAL + 现有内容寻址文件存储 | 单机、低运维；事务支持实时查询 |
| Web | FastAPI + Vue 3 + TypeScript + Vite | 后端复用 Python；前端独立构建 |
| 实时事件 | SSE + 普通 REST | 单向运行事件推送，避免双向长连接的额外复杂度 |
| 测试 | Pytest + Playwright | 复用已有测试，并补充浏览器与真实模型实验 |

初期不引入微服务、Redis、Kafka、分布式 worker 集群、多 Agent 编排或独立图数据库。

## 2. 现状分析与改造依据

### 2.1 现有工程基线

原项目已有 `adapters/`、`core/`、`llm/`、`models/`、`tools/`、`sandbox/`、`knowledge/`、`retrieval/`、`skills/`、`evolution/`、`evaluation/`、`verify/` 和 `report/`。`core/orchestrator.py` 是单次执行的中心；`README.md` 描述现有命令、运行目录和适配方式。原有题目、知识和 Skill 文件继续作为资产使用。

| 位置 | 源码现状 | V3 决策 |
|---|---|---|
| `core/orchestrator.py` | 同时执行初始化、检索、模型调用、工具执行、验证、报告 | 收敛为生命周期与循环控制；通过已有模块完成具体职责 |
| `core/context_manager.py` | 将结构化状态拼接成两个消息；近期观察取末三项；字符串长度裁剪 | 改为消息历史 + Notes/Todo + 动态上下文投影 |
| `core/orchestrator.py` 检索部分 | 每轮检索将知识写入近期观察列表 | 知识和工具观察独立存储；默认按需检索 |
| `models/tool.py` / `tools/schema.py` | ToolCall 强制 goal，可附假设、预期及证据字段 | 模型端只提交工具名与参数；旧字段保持可选兼容 |
| `core/planner.py` | 基于类别与关键词组织固定阶段 | 转为可选初始提示与动态待办；不作门控 |
| `core/failure_memory.py` | 基于动作签名限制重复 | 记录重复及实际反馈，供调试和提示，不仅凭签名判失败 |
| `llm/gateway.py` / `llm/base.py` | 已有生成响应与累计用量；部分字段缺失以 0 表示 | 按请求统计真实用量、错误与结束原因 |
| `core/budget.py` / Orchestrator | 预算结构已有，Orchestrator 固定每轮计费 | 独立记账真实调用、重试、工具调用与时间 |
| `verify/format_validator.py` | 正则匹配返回 accepted，validator_type 为 local | 明确 format-only，不能作为独立正确性验收 |
| `core/orchestrator.py` 验证段 | 拒绝后切换 SOLVING，但未真正重入主循环 | 将候选提交与验证反馈放在统一循环内 |
| `core/events.py` | 追加 JSONL、哈希链和未完成调用诊断 | 兼容旧日志；正式版统一持久化事件与快照 |
| `sandbox/docker_runtime.py` | 尚为未实现 stub | 独立完成 Runtime 实现和隔离测试；现有本地模式仅用于可信测试环境 |
| `evaluation/metrics.py` | `pass_at_k` 忽略 k；以旧 accepted 计正确 | 按任务分组、按独立验收计算、缺失项单列 |
| `evolution/` | 已有经验提取与晋升原语 | 第一阶段归档为主，不把它放入实时 Agent Loop |
| `config.py` | 配置根、有效采样参数与实际模型记录需统一 | 固化 EffectiveConfig，保存实际生效值 |

### 2.2 真实运行数据基线

重新读取 `runs/*/run_manifest.json` 与 `state.json`，区分有终态与缺失终态的本地历史记录；Mock 记录单独计数，不作为真实能力证据。缺失终态的真实模型记录单独作为导入诊断。

| 统计对象 | 当前数量 | 正式工作台展示 |
|---|---:|---|
| 完整真实模型 Run | 2 | 是 |
| 完整 Run 的事件 | 110 | 是 |
| 缺少终态的真实模型配置记录 | 2 | 导入诊断，不能推断最终状态 |
| Mock 测试 | 85 | 否，仅测试报告 |

两条同题记录没有独立验收成功记录，不能推算整体解题能力。历史旧 Token 计数按 legacy 展示，不伪造真实调用用量。

## 3. 系统总体架构

```text
CLI ───────────┐
Web Console ───┼── RunService / ReadService / EvaluationService
Evaluation CLI ┘                    │
                                    ▼
                         Orchestrator (single loop)
                        ┌───────────┼───────────┐
                     Context       Gateway    Tool Registry
                    + Notes/Todo     │            │
                    + Skills       Qwen3       Runtime
                    + History       14B        Workspace
                        │                          │
                        └──────── Events / Artifacts ┘
                                    │
                         Repository / Validator / Report
                                    │
                           SQLite + Artifact files
```

依赖方向：API/CLI → Service → Orchestrator；Orchestrator 依赖 Gateway、Context、Registry、Runtime 与 Validator 的接口，不依赖 Web；Repository 为持久化与查询提供统一实现；事件由业务模块发出，前端消费投影。评测服务通过 RunService 创建真实运行，不单独实现模型循环。知识和 Skill 可单独更新索引，但每次运行固定使用版本快照。

### 3.1 模块职责

| 模块 | 职责 | 不承担的职责 |
|---|---|---|
| RunService | 创建运行、管理 worker、取消、输入排队、运行查询 | 不生成模型动作 |
| Orchestrator | 执行单次 Agent 循环、协调动作和结束条件 | 不解析 HTTP，不实现知识索引 |
| Gateway | 模型请求、适配、规范化响应、请求统计 | 不修改任务计划 |
| ContextManager | 组装消息、按需压缩、预算控制 | 不替模型判断任务策略 |
| Notes/Todo | 任务内记忆与可编辑计划 | 不强制每轮更新 |
| ToolRegistry/Executor | 工具描述、参数检查、实际执行、反馈 | 不评价解题成功 |
| Runtime | 管理每个 Run 的执行环境与生命周期 | 不持有模型 API 密钥 |
| Knowledge/Skill | 提供来源明确的知识和版本化资源 | 不预置题目答案 |
| Validator | 独立验收候选交付物 | 不提供标准答案给模型 |
| Repository/EventJournal | 保存事件、快照、消息、运行元数据 | 不执行模型动作 |
| Report/Evaluation | 报告、实验组统计、失败归因 | 不将格式检查当作成功 |

V3 的“Engine”是职责划分，不要求每个职责新增独立包。Notes/Todo 可直接实现为现有 ContextState 的扩展；BudgetLedger 可在现有 `core/budget.py` 内实现；Observation Reducer 保持现有模块。禁止出现两套同义模块长期并行维护。

## 4. Agent Loop 与状态管理

### 4.1 统一循环

核心流程保持为：任务准备 → 构造上下文 → 模型推理 → 动作执行及反馈 → 记录状态 → 进入下一轮或终止。每次推理由同一 Run 内的唯一控制器发起。计划、笔记和工具反馈作为正常交互记录，不需要额外的规划 Agent 或评价 Agent。

| 环节 | 输入 | 输出与行为 |
|---|---|---|
| Prepare | Challenge、有效配置、运行环境 | RunManifest、初始目标、工具清单、历史空状态 |
| Context | 任务、消息、笔记、待办、工具与必要参考 | 模型请求及 ContextProjectionMeta |
| Generate | 消息、工具 Schema、采样配置 | ModelResponse、使用量、结束原因 |
| Interpret | 原生工具调用或兼容动作 | 已解析动作、可读消息或解析错误 |
| Execute | 已解析工具调用 | ToolResult、Artifact、事件 |
| Update | 规范化观察、消息、计划与笔记变更 | 更新快照；保留原始运行反馈 |
| Validate | 候选交付物引用 | 独立验收、格式结果或无验收器状态 |
| Finish | 最终终止条件 | 最终状态、报告、资源清理 |

候选提交进入 VERIFYING；被验收拒绝时，将简明验收反馈作为正常消息加入当前会话，预算允许即回到 SOLVING。验收通过则结束。没有「完成但未验证」这种状态：运行结束时要么交付值通过了验收（SUCCEEDED），要么没有通过（STOPPED/EXHAUSTED）。没有独立验收器的题目由目标自己的返回内容判定：交付值必须原样出现在本次 run 收集到的目标响应字节里，否则一律拒绝。模型主动报告无法继续时记录 NO_PROGRESS 原因并结束。解析失败与服务异常应保留诊断，不创建虚假的工具结果。

### 4.2 简洁动作协议

优先使用部署后端支持的原生 function calling，动作必需内容仅为工具名和参数。旧 JSON 协议可兼容 `kind/tool_name/arguments`；goal、hypothesis_id、expected_observation、evidence_to_capture 均降为可选。模型可以用正常简短文字表达计划或总结，不要求输出内部推理过程、置信度与多级证据对象。

示例（仅展示通用文件读取协议，非实际运行）：

```json
{"kind":"tool_call","tool_name":"workspace.read","arguments":{"path":"notes.txt"}}
```

实际 `workspace.read` 的字段名及必填项应由当前 Registry Schema 生成，前端及系统提示均不另外维护手写副本。工具响应继续采用原有 ToolResult，增加可选 preview、artifact metadata 等字段，见第 7 节。服务端生成调用 ID 与运行元数据；模型无需自行构造数据库 ID。

### 4.3 规划与笔记

新增轻量 `todo.list`、`todo.update`、`notes.list`、`notes.update` 语义接口（最终注册命名遵循现有工具命名约定）。Todo 记录 `id, text, status, updated_at`，状态为 pending/in_progress/done；Notes 记录 `id, text, optional_refs, updated_at, revision`。模型自主决定何时读写，不强制每轮更新。用户通过工作台补充任务信息时，作为独立 user 消息记录，不能覆盖原任务快照。Todo 的完成状态仅表示模型进度，不作为独立验收依据。

笔记支持事实、推测和待确认信息共存。引用是可选辅助字段；有引用的笔记也不能自动升格为经过验证的事实。原有 Hypothesis/VerifiedFact 在后台兼容保留，现阶段不作为必填模型输出。

### 4.4 生命周期

Run 状态保留 CREATED/PREPARING/RECON/SOLVING/VERIFYING/SUCCEEDED/FAILED/EXHAUSTED/CANCELLED，增加 INTERRUPTED、STOPPED（模型主动停止）。不再有 COMPLETED_UNVERIFIED：验收通过才是成功，验收没通过就不是成功，没有中间态。RECON 仅为可选准备阶段，不能用固定题型阶段限制动作。

| 当前状态 | 下一状态 | 条件 |
|---|---|---|
| CREATED | PREPARING | worker 开始处理 |
| PREPARING | SOLVING / RECON | 环境和配置就绪 |
| RECON | SOLVING | 准备结束 |
| SOLVING | VERIFYING | 提交候选 |
| VERIFYING | SOLVING | 拒绝且可以继续 |
| VERIFYING | SUCCEEDED | 独立验收通过 |
| VERIFYING | STOPPED | 交付的值被验收拒绝，且模型坚持交付 |
| SOLVING/VERIFYING | EXHAUSTED / STOPPED | 全局资源耗尽或明确停止 |
| 任意非终态 | FAILED / CANCELLED / INTERRUPTED | 系统故障、确认取消、进程中断 |

Job 的 QUEUED/RUNNING/CANCEL_REQUESTED/FINISHED/INTERRUPTED 属于调度层，不替代 Run 状态。VerificationStatus 独立记录 NOT_CHECKED/FORMAT_VALID/VERIFIED/REJECTED/UNAVAILABLE/ERROR。终态不可随意覆盖；重跑生成新 Run ID，保留 parent_run_id；离线独立复核以附加验证记录体现，不悄悄改写原始执行终态。

### 4.5 预算和停止原因

真实计数包含 model_requests、model_turns、tool_calls、input_tokens、output_tokens、elapsed_seconds；解析修复请求和后端重试也算模型请求。最大步数与工具调用上限分离。Token 记录 reported/estimated/unknown，未知不等于零。使用单调时钟测量本次运行；停止码明确为 max_steps_reached、token_budget_exhausted、tool_call_limit_exhausted、wall_time_exhausted、user_cancelled、model_stopped、runtime_error 等。模型进入下一轮之前检查可用预算，单次模型输出限制不超过剩余可分配资源。

## 5. Qwen3-14B 模型适配

### 5.1 目标与现实边界

14B 模型并不意味着必须使用严格规则引擎。模型保留任务推理、计划修改和工具选择职责；Harness 解决协议、信息持久化、运行统计及可读反馈等工程问题。长上下文、Thinking、知识检索是否有收益由真实实验决定。当前两条同题运行不能用于承诺复杂任务成功率。

### 5.2 EffectiveConfig

沿用 `config/models.yaml`，在运行前合并 CLI/Web 参数、任务资源配置和模型默认配置，校验后冻结 EffectiveConfig；Gateway 实际接收同一配置。快照保存 `model_id, model_revision, tokenizer_revision, backend, quantization, effective_context_window, max_output_tokens, thinking, sampling, request_timeout, retries` 以及版本摘要。部署信息未知则记录 unknown；凭证仅记录配置状态。

| 参数 | 当前项目值 | V3 初始实验选择 |
|---|---|---|
| max_model_len | 32768 | 保持 32768 或使用部署实际值中更小者 |
| max_output_tokens | 2048 | 对比 2048/4096/8192；初始真实实验以 4096 为配置建议 |
| thinking_default | false | Thinking / Non-thinking 均可选；不规定固定阶段切换 |
| Thinking 采样 | 0.6/0.95/top_k 20 | 先保留项目配置 |
| Non-thinking 采样 | 0.3/0.8/top_k 20 | 先保留项目实际值，再与模型卡建议值对照实验 |
| YaRN | false | 不默认启用 |
| timeout/retries | 120s/2 | 根据部署实测延迟调整并记录 |

表中 V3 参数为设计起点，不是已验证最优配置。Thinking 支持方式、tokenizer 版本及实际窗口以真实部署兼容性测试为准。使用模型官方说明作为配置参考，而不是把某个版本的后端启动参数硬编码进 Harness。

### 5.3 Gateway 契约

扩展现有 LLMResponse，保留 `text, tool_calls, reasoning_content, input_tokens, output_tokens, finish_reason`，用可空值表达缺失用量，并添加 `request_id, backend_model_id, usage_source, latency_ms, error_code`。记录应用层实际请求次数与逻辑轮次。模型可见内容优先使用后端提供的标准 assistant/tool 消息，内部诊断数据单独保存，界面默认展示模型可见回复与调用摘要，不要求保存或展示隐含推理。

原生工具调用与兼容 JSON 解析共享同一动作对象。多调用响应若部署契约支持则逐项记录、按顺序关联结果；首期不引入并发工具执行。输出长度截断、无合法动作、参数不合规、后端错误分别记录。错误反馈使用简短、具体的可读信息；允许有限格式修复请求，纳入实际预算。不得吞掉错误并填充成功消息。

## 6. Context Engine：自然增长与按需压缩

### 6.1 信息结构

模型上下文不等于数据库所有状态。采用稳定前缀 + 当前任务快照 + 对话历史 + 按需资源的组织方式。系统保存完整历史，模型请求是当前所需的投影。

| 信息块 | 内容 | 生命周期与保留策略 |
|---|---|---|
| System | 角色、任务环境说明、简单动作协议 | 始终保留，稳定短文本 |
| Task | 题目标题、描述、交付要求、运行配置摘要 | 始终保留，不被历史摘要覆盖 |
| Tools | 当前环境实际提供的工具 Schema | 根据 Runtime/Profile 提供，保持本次运行稳定 |
| Todo/Notes | 当前计划、长期有用信息 | 保留最近有效版本，按需读取完整内容 |
| Recent messages | 真实模型回复、工具观察、用户补充 | 完整保留最近交互，工具反馈优先于旧参考资料 |
| Loaded skill/knowledge | 已主动获取或初始化选取的相关参考 | 独立于观察，按需进入上下文 |
| History summary | 已压缩的旧对话摘要及来源范围 | 需要时生成，保存原始历史与版本 |
| Artifacts | 长输出及文件引用 | 外部保存，通过工具按需读取 |

### 6.2 Token 计算与压缩策略

使用部署 tokenizer 对最终序列计量，包含 chat template、工具 schema 和消息开销。总请求空间 = 实际上下文窗口 − 本轮预留生成空间 − 安全余量。系统、任务、工具本身也占输入预算，不能重复扣除；先测量它们，再确定其余内容可用空间。tokenizer 不可用时明确使用估计值，并留较大余量；服务端报告的 usage 用于回填统计。

默认自然增长，只有预测接近可用上限才压缩。初始软触发比例可设为 0.8，属于实验参数。首先将超长工具反馈保存为 Artifact，并在消息保留可读预览及引用；其次移除已经不相关的参考片段；然后对较旧的完整交互组生成摘要，不拆散工具调用与对应结果；最后保留任务、近期反馈、当前 Notes/Todo 和摘要。如果不可压缩内容已超过容量，记录清晰的 context_overflow 诊断，不静默截断整个任务。

摘要生成属于真实模型请求，若摘要失败可退回确定性的旧消息索引与原始引用，不丢弃源数据。每次压缩保存前后消息范围、Token 估计、被压缩引用、压缩方法和摘要版本。需要追溯时通过历史索引读取原消息。工具观察和检索知识绝不共用 `recent_observations` 列表。

### 6.3 模型侧提示设计

系统提示应表达目标、工具使用方式、当前环境、任务结果提交方式及基本数据来源区分。不要重复每一类工具的使用说明，不加入大量固定工作流，不要求每轮先填写假设再行动。Todo、Notes 与 Skill 的使用说明由相应工具描述提供。原 `ContextManager` 中题型专用长提示迁入独立知识资源，是否加载由实际相关性决定。

### 6.4 Context Inspector

每个 model.request 记录 ContextProjectionMeta：`request_id, message_count, input_tokens_estimate, measured_or_estimated, tool_schema_tokens, source_message_ids, compacted_ranges, note_revision, skill_refs, knowledge_refs, output_reserve`。主工作台只显示用量和近期反馈；高级诊断可查看请求构成、截断、摘要及版本。页面只读，不影响模型实际输入。

## 7. Tool Engine 与 Runtime

### 7.1 复用已有工具接口

保留现有 Registry、Executor、Workspace、ArtifactStore、SessionManager 和 RuntimeProfile。工具名、参数 Schema、描述由同一 Registry 提供。UI 不复制工具执行实现。工具清单根据实际运行环境提供，不一次性将无关的全部工具都加入每个模型请求；初始工具清单固定并记录，后续能力发现作为可选特性实验。

| 工具类 | 现有来源/改动 | 用途 |
|---|---|---|
| Workspace | `tools/workspace.py` | 读取、写入、搜索当前任务工作区 |
| Artifact | `tools/artifact.py` | 查看保存的运行产物及元数据 |
| Execution | `tools/executor.py` | 调用任务环境已有工具并返回结果 |
| Session | `tools/session.py` | 持久交互会话的生命周期管理 |
| Knowledge | `knowledge/manager.py` | 查询带来源的知识片段 |
| Skill | `skills/loader.py` | 按需读取技能说明与参考资源 |
| Notes/Todo | ContextState 扩展，新增注册 | 运行内的记忆与动态计划 |

具体题目环境、工具及访问范围由已有 Challenge/RuntimeProfile 与授权登记确定。无需把题型专用执行路径写入 Agent Loop。环境级隔离和权限由 Runtime 统一实现，模型不承担基础设施管理职责。

### 7.2 反馈契约

`ToolResult` 保留 tool_call_id、status、exit_code、summary、stdout_artifact、stderr_artifact、truncated、duration_ms。增加可选的 `preview`, `output_size`, `artifact_refs`, `error_category` 与结构化元数据。正常情况下直接返回短结果；长输出保留原始文件及可读预览。错误必须给出实际状态与可复核信息。空输出、非零退出码、超时、会话丢失是不同反馈，不能统一标记为“假设失败”。

现有 Observation Reducer 可以复用，但应通过通用契约呈现来源和截断情况。不要以摘要完全替代原始数据；模型可按需读取原始 Artifact。工具完成只代表调用状态，不自动将假设或最终答案标为正确。

### 7.3 重复与失败反馈

FailureMemory 继续记录动作签名、观察摘要、次数和时间，作为运行诊断。重复签名不等于重复失败；环境可能发生变化。仅在观测到连续相似反馈时提供简短提示，允许模型根据实际反馈继续或修改计划。全局资源预算决定任务停止，不新增多层局部审批与策略门控。工具参数不合法和环境访问不合法仍由 Registry/Runtime 明确拒绝并记录。

### 7.4 Runtime 工程契约

`SandboxManager` 继续作为运行环境入口，补齐 Runtime 的 prepare/close/status 生命周期。Workspace 与 Artifact 目录按 Run 分离。执行器负责超时、会话回收、资源状态与返回码；模型推理进程与执行环境解耦。DockerRuntime 当前为 stub，完成真实隔离验收后再用于不可信任务；LocalSubprocessRuntime 保留为可信本地开发和回归测试模式。运行环境只接收任务所需数据，不接收控制端模型凭据、独立标准答案库等管理资产。

RuntimeProfile 固定环境镜像或软件版本、工具集合及资源限额，任务登记保存引用而非任意运行时配置。Web 仅展示运行环境准备、运行、停止、异常和资源状态；不依赖页面本身提供隔离。

## 8. Knowledge、Skill 与经验管理

### 8.1 知识检索

现有 `knowledge/` 与 `docs/knowledge/` 继续使用，FTS5 为默认索引。索引以文档版本、片段位置和摘要作为基本元数据。知识查询结果包含标题、来源、片段和版本，不与环境事实混淆。任务初始化可提供精简的相关资源目录；后续由模型按需查询，不在每一轮无条件重复检索。现有 vector/code_graph/GraphRAG 模块保留但默认关闭，是否升级通过消融实验决定。

### 8.2 Skill 组织

采用渐进式披露：工具/索引先展示 skill_id、名称和短描述，需要时读取主体，再按需读取参考资源。保留现有 `skill_registry/` 目录及已有 YAML Manifest、Playbook，兼容提供 `SKILL.md` 形式的入口。第一阶段不强制迁移全部文档，不自动执行 Skill 中的任意脚本。

```text
skill_registry/<skill-id>/
  manifest.yaml             # 沿用实际已有 manifest 格式，由兼容 loader 读取
  SKILL.md                  # 拟新增轻量入口，可由现有 Playbook 映射
  references/               # 按需阅读的知识资源
  examples/                 # 通用示例，不含评测题目答案
  tests/                    # 资产格式或通用回归测试
```

Skill Manifest 最小字段为 `id, name, description, version, entry, references, provenance`；兼容已有字段，未填写内容不凭空生成。Skill 版本固定到 RunManifest；模型可同时参考多个相关 Skill，但没有必须遵循的固定步骤。已有 8 个 Skill 作为初始资产，不声称已经验证其收益。正式评测不可使用相同测试题答案或特定解题轨迹作为知识输入。

### 8.3 经验归档与演化

实时循环只记录运行；运行结束后异步或离线生成简短经验摘要。第一阶段三类资产：RunExperience（原始运行引用与总结）、CandidateSkill（人工可编辑的候选资源）、PublishedSkillVersion（正式版本）。已有 `experience_filter`、`pattern_miner`、`skill_extractor`、`validator`、`promotion` 模块作为后续扩展基础，不要求先实现全链路。

候选资源应标记来源真实 Run、是否独立验收、适用条件、形成时间和版本。失败经验可保留用于分析，但不能假装成已验证成功经验。正式评测使用冻结的资产集合，新增 Skill 需在独立任务集合上比较效果再纳入正式版本。Mock 数据不进入经验库。近期人工选择候选资产即可，不建设庞大的自动审批流水线。

## 9. 事件、持久化与数据模型

### 9.1 实体简化

Workspace 组织实验；Task 登记固定版本题目；Run 表示一次真实模型实验；EvaluationBatch 组织若干 Run。Job 是可选的调度记录，初期可与 Run 一对一，不另建复杂项目实体。TestExecution 属于独立测试存储。ModelCall、Message、ToolCall、ArtifactRef、ValidationRecord、Note、Todo、Event 以 run_id 关联。

| 实体 | 关键字段 |
|---|---|
| Workspace | workspace_id, name, created_at |
| Task | task_id, workspace_id, challenge_id, dataset_version, challenge_digest, profile_ref |
| Run | run_id, task_id, model_id, execution_origin, status, verification_status, reason, parent_run_id, revision, last_seq, created_at, ended_at |
| Manifest | run_id, effective_config, model/version refs, dataset digest, skill versions, index version, harness revision, runtime profile |
| Message | run_id, message_id, role, content_ref/preview, tool_call_id, created_at |
| ModelCall | request_id, run_id, turn_id, actual_model, usage, usage_source, finish_reason, latency_ms, error_code |
| ToolCallRecord | tool_call_id, run_id, request_id, tool_name, status, result_ref, started_at, completed_at |
| Note/Todo | run_id, entity_id, revision, text, optional_refs/status, updated_at |
| ArtifactRef | run_id, artifact_id, digest, kind, size_bytes, relative_key |
| ValidationRecord | validation_id, run_id, candidate_digest, kind, validator_version, verdict, created_at |
| Event | run_id, seq, event_id, schema_version, event_type, time, correlation_id, payload |
| EvaluationBatch | batch_id, dataset_version, frozen_config_digest, status, member_run_ids |

旧 Attempt、Evidence、Hypothesis 等模型通过关联事件和旧 JSON 兼容，暂不要求建立复杂证据图数据库。对象引用、事件 ID 与运行序号由系统自动生成。

### 9.2 存储方案

初期使用单 SQLite 数据库 `var/runtime/harness.sqlite3` 作为正式运行与事件的权威数据源；大型输出继续使用 Run 对应的内容寻址 Artifact 文件。原始 `runs/<id>` JSON、JSONL 与报告作为兼容导出，不再与数据库进行双向独立写入。测试使用 `var/test/` 或 pytest 临时目录，不共享正式数据库。

主要表：workspaces、tasks、runs、run_manifests、messages、model_calls、tool_calls、notes、todos、artifacts、validations、events、evaluation_batches、evaluation_members。`events` 主键 `(run_id, seq)`；`model_calls.request_id`、`tool_calls.tool_call_id` 唯一；运行查询索引 `(task_id, created_at)`、`(status, created_at)`；事件按 `(run_id, seq)` 分页。SQLite 启用 WAL、foreign_keys、合理 busy_timeout，版本化 migration。首期每个 Run 单写者，先完成单机串行/有限并发测试，不部署复杂分布式锁。

事务原则：运行状态、关联调用状态、事件序号与快照更新在同一逻辑提交内完成。Artifact 先写临时文件、计算摘要、原子落盘，再事务登记引用；异常产生的无引用文件通过离线诊断清理。状态缓存可以由事件与持久化快照重建。数据库是实时查询来源，JSONL 是导出和旧数据兼容形式。保留原有哈希链时标记摘要算法版本，旧格式不可宣称覆盖未参与摘要的字段。

### 9.3 事件字典

| 事件 | 默认日志级别 | 内容 |
|---|---|---|
| run.created / run.started / run.finished | L0/L1 | 状态、时间、终止原因 |
| model.requested / model.responded | L1 | 请求 ID、模型、轮次、用量、延迟 |
| model.error / action.invalid | L1 | 实际错误及诊断 |
| tool.started / tool.completed | L1 | 工具名、关联 ID、状态、耗时、结果引用 |
| user.message / assistant.message | L1 | 消息预览与引用 |
| todo.updated / note.updated | L2 | 版本、变更摘要 |
| skill.loaded / knowledge.retrieved | L2 | 资源来源、版本、片段引用 |
| context.compacted | L2 | 压缩范围、预算变化、摘要引用 |
| validation.recorded | L0 | 类型、结论、候选摘要 |
| runtime.status / artifact.created / usage.recorded | L2/L3 | 环境、产物、诊断元数据 |

事件封装示例（协议示例，不是运行记录）：

```json
{"schema_version":3,"run_id":"<run-id>","seq":1,"event_type":"run.created","level":"L1","time":"<UTC-time>","correlation_id":null,"payload":{"status":"CREATED"}}
```

前端显示级别按事件字典映射；日志过滤不改变后台记录。事件内容仅包含可展示的结构化信息与引用，原始响应、敏感凭据或大型产物不直接进入常规 SSE 流。

### 9.4 真实运行与 Mock 的硬性数据契约

真实 Run 的 `execution_origin=real_model` 必须来源于实际 Gateway 类型和调用记录，而非前端开关或模型名称字符串。正式仓库仅接受此类执行；Mock 使用 TestExecution + TestRepository。历史导入基于 manifest、实际事件与终态文件分类；无法确认实际模型执行的记录单独进入导入诊断。真实模型人工构造的基础能力测试是实际推理实验，但分类为 capability_test，不混入完整 CTF 任务成绩。

导入流程：读取 Manifest → 判定来源 → 检查终态与事件 → 映射旧字段 → 写入正式仓库或诊断目录 → 输出导入数量与原因。重复导入以 run_id 与摘要判断，保持幂等。不得把旧格式 accepted 映射为 VERIFIED。默认界面无数据时展示空状态，而非生成演示 Run。当前旧 HTML 原型仅为已存在的真实历史回放，不代表实时服务实现。

### 9.5 中断与恢复

首期支持可靠的历史回放、未完成调用诊断、确认取消和新 Run 重跑。保存每轮完整提交点，进程异常时记录 INTERRUPTED 和最后已知状态；不把未完成的工具调用推断为成功。跨进程无损续跑是后续扩展，需验证消息历史、运行环境、工具会话与预算的恢复一致性。在此之前，UI 使用“重新运行”而非宣称“无缝恢复”。

## 10. 独立验证、评测与真实模型实验

### 10.1 验证语义

保留现有 LocalFlagValidator、FormatFlagValidator、TraceValidator，统一增加 `validation_kind`（independent/format/trace）。本地受控题目使用外部独立验收；有正式评测接口的任务使用该接口返回值；仅有格式规则时标记 FORMAT_VALID，不计成功；TraceValidator 评价过程记录，不替代答案验证。没有可用验证器则保留 UNAVAILABLE。报告分别显示运行终态、结果验收和轨迹状态。

独立验收不能读取模型自评作为标准答案，标准答案数据不进入模型上下文和任务工作区。最终候选的拒绝反馈不包含标准答案。评价指标按任务可验收范围定义，未知样本不得被无声排除或计作通过。

### 10.2 指标口径

| 指标 | 定义 |
|---|---|
| 独立验收覆盖率 | 已获得独立 verdict 的运行 / 纳入实验的运行；另列不可验收数量 |
| 全量任务达成率 | 已独立通过的运行 / 全部预定真实运行（同时给出未验证及基础设施错误数量） |
| 条件正确率 | 已独立通过 / 有独立 verdict 的运行；无 verdict 时 N/A |
| pass@1 | 对固定任务集合，每题真实重复运行通过比例的平均值 |
| pass@k | 每题有 n 次有效独立重复、c 次通过且 n≥k 时，1 − C(n−c,k)/C(n,k)，按题平均；未满足条件单列 |
| 结构化输出合规率 | 首次有效动作数 / 需要动作的模型响应数；另列修复后有效率 |
| 工具正常完成率 | 正常完成的实际工具调用 / 实际调用数，不等同于任务正确率 |
| 资源成本 | 报告输入、输出、总 Token、请求次数、工具次数、运行时间及用量缺失情况 |
| 重复与截断 | 重复反馈比例、长度截断次数、上下文压缩次数及诊断记录 |
| 工程可靠性 | 基础设施错误、中断、状态一致性及持久化完整性 |

旧记录无真实 usage 时不参与真实 Token 成本均值；没有成功样本时 tokens_per_solve 为 N/A。评测按真实模型版本、配置、任务版本分组，不能把 Mock、人工辅助运行和自主运行混合。记录交互事件以区分 assisted/autonomous。数据集固定，任务重复运行从一致初始环境开始，注明 seed 是否得到后端支持。

### 10.3 三阶段实验

**阶段 A：模型接入与基础能力。** 使用真实模型和具有确定答案的小型通用任务测试工具 Schema 合规、长短输入的信息提取、多轮事实保持、错误反馈理解和候选验收；同时检查真实 usage、finish_reason、Thinking 配置是否生效。初期建议每类若干样本，先暴露接入问题再扩大规模。测试模型必须为真实 Qwen3-14B，而不是预置 Mock 响应。

**阶段 B：Harness 消融。** 选固定授权题目子集（例如先 10–15 道，包含可独立验收、不同难度与任务类型），固定模型、数据集、预算和运行时；每题建议至少三次真实独立运行。先比较最低可运行基线与新 Context；再分别比较 Notes/Todo、知识、Skill。组合实验选择有效机制，避免把存储和界面变化当作模型能力提升原因。

| 组别 | 实验变化 | 研究目的 |
|---|---|---|
| A0 | 修复验证、记账、接口后，保留基础消息循环 | 建立可信基线 |
| A1 | A0 + 自然上下文增长/压缩 | 信息保留与上下文收益 |
| A2 | A1 + Notes/Todo | 任务内记忆和规划收益 |
| A3 | A1 + 按需 FTS5 | 知识检索增益 |
| A4 | A1 + 版本化 Skill | 过程性知识增益 |
| A5 | 组合已显示收益的机制 | 整体表现与成本 |

**阶段 C：参数与泛化。** 分阶段比较 Thinking 开关、输出上限、上下文软触发比例；每次尽量改变一个主要变量，再观察交互影响。选独立留出任务验证可复现性。可进一步扩大 XBOW 或 Range 实验，但不预设达到某成功率。历史同一道题的两次运行仅用于问题复盘，不用来挑选对该题过拟合的评测配置。

### 10.4 失败归因

每次真实 Run 保留终止原因及原始诊断。失败可归因为模型输出不合规、后端异常、上下文过长/截断、信息丢失、工具环境错误、预算终止、模型停止、独立验收拒绝或未知。分类可由确定性规则与人工复核生成；不是对模型私有思考的猜测。模型能力问题与系统工程问题分别统计。

## 11. Web Console 最终产品设计

### 11.1 设计定位

沿用上传的深色工作台截图风格：左侧工作空间及真实运行列表，中央 Agent 消息与行动日志，右侧按需显示 Todo/Notes/产物；底部输入与运行管理。默认界面为日常研究工作台，不是复杂安全审计看板。高级上下文、用量、验证、事件与证据详情通过折叠面板或专门标签展示。

桌面布局示意（仅页面结构，不是执行记录）：

```text
┌──────────────┬───────────────────────────────────────┬──────────────────┐
│ Workspace    │ 当前任务 / 模型 / 状态 / Token / 时间  │ Todo              │
│ 任务清单     ├───────────────────────────────────────┤ Notes             │
│ 真实运行     │ Agent 消息 / 操作反馈                  │ Artifacts         │
│ Skill / 知识 │ 行动日志 L0 / L1 / L2 / L3              │ [折叠 / 展开]     │
│ 评测         │                                       │                  │
│ 设置         ├───────────────────────────────────────┴──────────────────┤
│              │ 输入任务补充 / 运行配置 / 取消 / 重新运行                 │
└──────────────┴──────────────────────────────────────────────────────────┘
```

视觉规范：深灰主背景、略亮的面板、低对比边线、紫蓝交互强调；状态色只用于成功、失败、耗尽等实际语义。参考 aisha 上传截图，未获取 artex 仓库源码，不宣称复用其实现。桌面优先，窄屏右栏改为抽屉，侧栏可折叠；日志虚拟列表按实际规模引入。

视觉规范由 `web/src/styles/tokens.css` 的语义层落地（唯一来源，组件不得另立主题）：

| 角色 | Token | 值 |
|---|---|---|
| 页面底色 | `--surface-page` | `#101621` |
| 侧栏 | `--surface-sidebar` | `#131B28` |
| 面板 | `--surface-panel` | `#182232` |
| 悬浮/选中表面 | `--surface-selected` | `#202D40` |
| 正文 | `--text-primary` / `--text-secondary` | `#E7EDF6` / `#A7B6CB` |
| 边界 | `--border-subtle` / `--border-control` | `#2A3547` / `#344257` |
| 交互强调 | `--accent` | `#B1A9FF` |
| 已验证/正常 | `--status-verified` | `#6ED2AC` |
| 未验证/耗尽/等待 | `--status-pending` | `#F0BD77` |
| 失败/错误 | `--status-failed` | `#EE8792` |

字号层级：页面标题 23px、区块标题 15px、正文 14px/1.6、日志与等宽 12.5px、辅助说明 12px；
间距层级 4/8/12/16/24/32px；控件高 36px（紧凑 32px），圆角 6px（控件）/ 9px（面板）。
提供「舒适/紧凑」密度切换，只改排版不改数据范围。浅色模式留待后续用同名 Token 实现。

### 11.2 页面功能

| 页面 | 默认功能 | 高级功能 |
|---|---|---|
| 工作空间 | 任务、最近真实 Run、创建实验 | 数据集版本与任务来源 |
| 任务清单 | 按类别、难度、状态筛选 | 任务配置摘要与历史实验 |
| 运行工作台 | 消息、日志、Todo、Notes、产物、预算、验证结果 | Model/Context/Events/Validation inspector |
| Skill | 列表、版本、描述、资源查看 | 候选经验、对照实验与版本回退 |
| 知识库 | 文档及来源、检索体验 | 索引版本、检索统计 |
| 评测中心 | 批次、真实运行、独立验证结果与成本 | 消融对比、重复实验、结果导出 |
| 系统设置 | 模型配置、运行环境、服务状态 | 部署诊断、导入诊断 |

主页面展示真实数据，未配置模型时显示未配置，未运行时显示空状态；缺失 Token 显示未知。历史回放和实时运行用明确标签区分。没有连通后端的静态网页不能显示“模型在线”或提供虚假的执行按钮。

### 11.3 工作台交互细节

- Run 切换：按 run_id 获取完整快照并订阅对应事件；切换时取消上一个 SSE 订阅。
- 日志：默认 L0/L1；支持级别、关键词、工具/模型类型过滤；暂停滚动仅冻结视图；清空视图不删除后台记录。
- 消息：区分 user、assistant、tool 与系统事件；长输出折叠并关联 Artifact；不将模型的假设显示为已验证事实。
- Todo/Notes：默认显示当前版本与更新时间，支持模型更新；运行中的用户补充通过独立消息入口，不直接覆盖模型状态。
- 产物：按类型及时间展示，点击查看元数据/受控预览/下载；原始 Artifact 与摘要区分。
- 任务控制：从已登记任务创建真实 Run；取消后先显示 CANCEL_REQUESTED，后端确认终态后显示 CANCELLED；重跑创建新的 Run。
- 人机协作：新增输入消息在模型请求边界加入队列并记录 seq；不打断正在执行的未知操作，不把人类输入混进自主实验成绩。
- 结果：清楚展示独立验收、仅格式匹配、尚无验证器和拒绝的区别。

### 11.4 后端 API

使用 `/api/v1`，CLI 和 Web 共用 RunService。所有列表支持分页或游标；响应使用 Pydantic DTO。创建运行使用幂等 request_id。服务首期适用于本地研究部署，访问控制和身份由统一应用入口处理，浏览器不直接持有模型后端凭证。

| Method | Path | 语义 |
|---|---|---|
| GET | /workspaces | 工作空间列表 |
| GET | /tasks | 已登记任务，支持过滤 |
| GET | /runs | 正式真实运行列表 |
| POST | /runs | 创建已登记任务的真实运行 |
| GET | /runs/{id} | 当前 RunSnapshot |
| GET | /runs/{id}/events?after_seq=&limit= | 分页历史事件 |
| GET | /runs/{id}/stream | SSE 增量事件 |
| GET | /runs/{id}/messages | 模型可见消息和结果预览 |
| GET | /runs/{id}/notes | 当前笔记 |
| GET | /runs/{id}/todos | 当前计划 |
| GET | /runs/{id}/model-calls | 模型调用与用量诊断 |
| GET | /runs/{id}/context/{request_id} | 上下文投影元数据 |
| GET | /runs/{id}/artifacts | 产物元数据 |
| GET | /runs/{id}/validations | 验收记录 |
| GET | /runs/{id}/report | 报告 |
| POST | /runs/{id}/messages | 提交运行中的用户补充 |
| POST | /runs/{id}/cancel | 请求取消 |
| POST | /runs/{id}/rerun | 创建新的运行 |
| GET | /runs/{id}/tool-calls | 工具调用与退出状态 |
| GET | /runs/{id}/artifacts/{artifact_id}/content | 产物正文、真实大小与截断标记 |
| GET | /runs/{id}/skills | 该运行实际使用的 Skill 版本（冻结 manifest） |
| GET | /skills | Skill 注册清单 |
| GET | /skills/{name} | Skill 注册清单与正文 |
| GET | /knowledge | 知识检索结果（空查询返回空集） |
| GET | /knowledge/documents | 知识文档目录（无相关性分数） |
| GET | /evaluations | 实验批次与统计 |
| POST | /evaluations | 创建固定配置的实验批次 |
| GET | /evaluations/{batch_id} | 批次详情：计划槽位、成员运行、指标与指标版本 |
| GET | /evaluations/compare?batch_ids= | 批次比较；不可直接比较时给出原因 |
| GET | /settings/status | 模型与环境配置状态（已配置/未配置/状态未知 + 真实服务时间） |

创建 Run 的拟议请求字段 `task_id, model_profile, budget_profile, thinking_override, request_id`；服务端生成 Run ID 与 EffectiveConfig，返回 202 和当前调度状态。RunSnapshot 包含 `run_id, task_id, status, verification_status, reason, model_id, usage, todo_count, revision, last_seq, created_at, ended_at`。未实现的功能在 UI 不显示可用状态。错误采用 `code, message, request_id`；未找到、状态冲突、参数无效和基础服务不可用分别映射 404/409/422/503。

### 11.5 SSE 与前端数据流

SSE 使用 `id: <seq>`，事件类型为 `event: run_event`，data 为序列化事件 DTO。初次加载快照得到 last_seq 后订阅之后的事件；重连使用 Last-Event-ID 或 after_seq，从持久化事件补齐。客户端按 run_id+seq 去重；遇到间隙重新拉取历史分页，禁止重复计费和重复显示。连接断开显示离线，不推断任务结束。终态事件到达后刷新最终快照与报告。心跳用于保持连接，不进入业务事件记录。

详情同步：事件按类型使相应资源失效，在约 300 ms 的合并窗口内刷新；终态触发一次完整对账（快照、用量、产物、验收）。每个资源独立维护 loading/error/updatedAt，一项失败不阻塞其他结果，旧数据保留。切换运行时递增订阅代次，旧请求的响应一律丢弃。

前端目录建议：`pages/WorkspacePage.vue`、`TaskPage.vue`、`RunPage.vue`、`EvaluationPage.vue`、`SkillsPage.vue`、`KnowledgePage.vue`、`SettingsPage.vue`；`components/RunHeader.vue`、`AgentMessages.vue`、`ActionLog.vue`、`TodoPanel.vue`、`NotesPanel.vue`、`ArtifactPanel.vue`、`ValidationPanel.vue`、`ContextInspector.vue`、`ModelCallInspector.vue`；`stores/run.ts` 管理快照与事件，`api/client.ts`、`api/stream.ts` 管理接口和重连。正式版数据源只有真实 Run API；前端测试 fixture 放在独立测试环境，不内嵌在生产构建。

## 12. 实施目录与模块迁移

```text
ctf-harness/
  config/                       # 现有配置，增加 Web/存储配置
  docs/                         # 最终设计与运行说明
  knowledge/                    # 现有知识资产
  skill_registry/               # 现有 Skill，兼容渐进式披露
  src/ctf_harness/
    adapters/                   # 保留
    core/                       # 简化 orchestrator；context、budget、events 改造
    llm/                        # 现有 Gateway 与适配器
    models/                     # 现有模型兼容扩展
    tools/                      # Registry/Executor/Workspace/Artifact/Session
    sandbox/                    # 补齐 Runtime 生命周期
    knowledge/ retrieval/       # 保留，默认 FTS5
    skills/ evolution/          # 保留，离线资产管理
    verify/ evaluation/ report/ # 修正验收与指标
    service/                    # 新增 Run/Read/Evaluation Service
    storage/                    # 新增 Repository、migrations、legacy_import
    api/                        # 新增 FastAPI、DTO、routes、SSE
    cli.py                      # 兼容原入口，复用 Service
  web/                          # 新增 Vue 工作台
  tests/                        # 现有测试扩展；独立 Web 测试
  var/runtime/                  # 正式真实运行数据库和产物
  var/test/                     # 测试临时数据
  runs/                         # 旧记录及兼容导出
```

具体改造顺序以现有源码为主，新增文件数量不是验收指标。已有 `core/state.py` 负责合法状态，`core/budget.py` 负责记账，`core/events.py` 负责事件接口；不另外新增同职责的 StateEngine、BudgetEngine、EventEngine。`core/planner.py` 可逐步降为兼容提示，旧字段读入后映射到 Todo；V3 主循环每轮仍调用 `Planner.build` 生成计划形状，但**不调用**它的阶段门控（`infer_progress` 全仓无调用点，阶段推进在 orchestrator 的 `_advance_plan`）。旧 `solve()` 可作兼容包装，内部使用统一配置和服务。原命令的 `--mock` 可保留给测试入口，但路由到 TestExecution，不出现在正式运行目录。

## 13. 分阶段开发工作包

| 工作包 | 主要变更 | 交付与验收 |
|---|---|---|
| WP0 基线冻结 | 保存源码版本、配置、已有真实记录；梳理旧测试 | 真实数据分类报告、兼容基线；85 条 Mock 与正式数据隔离 |
| WP1 模型接口与记账 | `config.py`, `llm/base.py`, `gateway.py`, 适配器, `core/budget.py` | 真实请求用量、结束原因、有效配置；缺失值正确 |
| WP2 统一循环与验收 | `core/orchestrator.py`, `models/tool.py`, `tools/schema.py`, `core/state.py`, `verify/` | 简洁动作；拒绝后可继续；格式匹配不能产生真实成功 |
| WP3 上下文与反馈 | `core/context_manager.py`, `observation_reducer.py`, `failure_memory.py`, Notes/Todo 注册 | 观察和知识分离，消息组完整，长输出可回读，重复反馈不盲目终止 |
| WP4 Runtime | `sandbox/`, `tools/executor.py`, 环境准备与资源清理 | 工具状态真实、运行环境隔离测试及会话回收 |
| WP5 小规模真实实验 | `evaluation/metrics.py`, runner 与实验配置 | 实际模型基础能力实验、固定任务子集、基线和 Context 对照 |
| WP6 数据与服务 | `storage/`, `service/`, `core/events.py`, CLI 兼容 | SQLite、历史导入、单写者、查询、快照、取消与诊断 |
| WP7 Web 工作台 | `api/`, `web/` | 真实事件流、消息、Todo/Notes、产物、评测、重连测试 |
| WP8 Skill 与经验 | `knowledge/`, `skills/`, `evolution/` 的轻量兼容 | 按需资源、版本快照、真实经验归档及独立对照实验 |
| WP9 完整评测发布 | `evaluation/`, `report/`, 文档、集成测试 | 可复算指标、真实运行报告、可部署控制台 |

依赖：WP0 → WP1/WP2 → WP3/WP4 → WP5；WP6 可在核心状态契约稳定后并行，WP7 依赖 WP6 的接口；WP8 在初步真实实验后进行，WP9 汇总。第一轮真实模型实验不需要等待 Web 全部完成。与 V2.2 相比，将基础模型适配与反馈闭环提前，避免先建设庞大管理系统再发现模型接入问题。

## 14. 验收与测试方案

工程功能测试可以使用 Mock、人工 fixture 和临时数据库，但真实模型性能指标必须实际调用模型。以下测试是实施目标，不代表已运行通过。

| 编号 | 测试 | 预期 |
|---|---|---|
| T01 | Mock Gateway 发起测试 | 仅 TestRepository 有记录，正式 `/runs` 不可见 |
| T02 | 导入原始历史目录 | 2 完整真实记录、110 事件；2 缺失终态诊断；85 Mock 排除 |
| T03 | 真实 Gateway 返回 usage | 输入、输出、总量与请求记录一致 |
| T04 | usage 缺失、重试及失败 | 未知不填零；每次请求保留独立记录 |
| T05 | native tool 与旧 JSON | 转换为同一内部动作，必填字段简洁 |
| T06 | 参数错误 | 返回明确错误，不伪造正常执行 |
| T07 | 模型输出截断 | 记录 finish_reason 和实际输出限制 |
| T08 | 格式正确但值不是目标交出来的 | 拒绝，不计成功；模型继续找 |
| T09 | 候选独立验收拒绝后仍有预算 | 回到 SOLVING，并收到可读反馈 |
| T10 | 候选独立验收通过 | SUCCEEDED + VERIFIED，终态仅提交一次 |
| T11 | 知识检索与工具反馈同轮存在 | 最新真实观察不被知识覆盖 |
| T12 | 超长历史与工具输出 | 按消息组压缩，源引用与原始产物可回读 |
| T13 | Notes/Todo 编辑 | 版本和历史正确，不强制阶段顺序 |
| T14 | 重复动作但反馈不同 | 不仅凭签名判定没有进展 |
| T15 | 工具超时或会话结束 | 真实状态、耗时、清理结果可查询 |
| T16 | Runtime 隔离/资源测试 | 按固定 Profile 验收，无宿主机凭据暴露 |
| T17 | 异常退出 | INTERRUPTED、最后提交快照、未完成调用可诊断 |
| T18 | 取消及重复取消 | 管理状态正确，不重复产生终态 |
| T19 | SQLite 事务与重启 | 状态、事件序号与快照一致，无重复记账 |
| T20 | 旧历史重复导入 | 幂等，格式 accepted 不升级为 VERIFIED |
| T21 | SSE 断开重连 | 从 last_seq 补齐、去重，无串 Run 数据 |
| T22 | UI 搜索/过滤/暂停 | 只影响视图，不影响执行及存储 |
| T23 | UI 无运行、未知用量 | 明确空状态和 N/A，不填演示数据 |
| T24 | 用户补充消息 | 独立事件，标记 assisted 实验 |
| T25 | pass@k 与缺失数据 | 与手算样例一致，按任务分组 |
| T26 | Skill 版本切换 | 旧 Run 仍可追溯原资产版本 |
| T27 | 真实 Qwen3-14B 基础能力测试 | 真实请求、实际评测结果、可复查配置与日志 |
| T28 | 固定子集重复实验 | 独立验收、真实指标、资源与终止原因完整 |

测试分层：单元测试覆盖数据模型与契约；集成测试覆盖 Agent Loop 和存储；Runtime 单独验收环境；浏览器测试覆盖 Web；真实模型实验验证模型能力。Mock 成功不能替代 T27/T28。任何模型成功率门槛需基于第一轮真实实验和项目实际验收要求制定，本文不虚构通过率。

## 15. 部署、配置与运行管理

首期单机部署：模型推理服务独立运行，Harness API/CLI 使用统一项目配置与存储；Web 构建后由本地应用服务或反向代理提供；执行环境由 Runtime 管理。模型与执行环境资源分别计量，运行配置与实验数据版本固定。开发时可使用现有 editable 安装方式，新增 API 与 Web 启动入口后统一写入 README；本文不把尚不存在的 V3 命令写成已经可用的命令。

配置文件：`models.yaml` 保持模型配置；`runtime_profiles.yaml` 保持环境配置；`policy.yaml` 保持授权与资源策略；`retrieval.yaml` 保持检索特性；新增 `console.yaml` 管理 API、存储路径、页面显示和服务绑定。存储目录通过配置注入，运行与测试必须分离。前端不读取服务凭据；所有真实模型请求通过后端 Gateway 产生记录。

备份包括 SQLite 一致性快照、关联 Artifact、题目与配置快照以及 Skill/知识版本。定期执行数据库完整性检查、无引用文件诊断、版本迁移回归。运行数据清理先确认批次引用与产物关联，不能通过清空前端日志删除原始实验。性能验收以实际服务器为准，记录事件延迟、页面查询耗时、模型延迟及运行资源；未进行部署测试前不承诺吞吐数字。

## 16. 最终取舍与版本边界

| 保留或增强 | 简化或移出主循环 | 暂缓 |
|---|---|---|
| 单 Agent、真实模型、通用工具接口 | 固定题型阶段、必填假设/证据协议 | 多 Agent 协同 |
| 自主 Todo、Notes、完整历史与按需压缩 | 仅签名重复硬拦截、每轮强制检索 | 大规模 GraphRAG |
| 按需知识、Skill、原始 Artifact | 自主成功评价、在线多级 Skill 审批 | 无人监督自动演化 |
| 真正独立验收、真实预算、Runtime | 复杂前端审计式布局、重复状态实现 | 无损跨进程续跑 |
| 真实运行 Web、评测与调试 | Mock 正式数据、格式成功误计 | 分布式任务平台 |

V3 的最终原则是：轻量核心、丰富能力、自然探索、自动记录、独立验证、渐进演化。整体设计为实施基线，模型采样参数、上下文触发阈值、实验样本数量和并发上限保留为可调实验变量。本文的架构、SQLite/FastAPI/Vue/SSE 选型与新增接口为设计决定，不是原代码已实现功能；原项目源码、既有 Web 原型均未在本次改写中修改，也未新增真实模型运行或实测性能数据。

## 17. 参考资料

**内部基线**：`README.md`；`docs/ctf-harness-plan.md`；`docs/architecture.md`；`docs/engine.md`；`docs/harness.md`；`docs/evidence-matrix.md`；实际 Python 源码；原始 Run Manifest、状态与事件记录；上一版 `CTF-Harness-V2.2-Real-Run-Design.md`。

以下是后续实施与实验可参考的公开原文入口，本文不依赖其最新版本的未经复核数值或具体后端启动参数：

- [Qwen3-14B 官方模型卡](https://huggingface.co/Qwen/Qwen3-14B)、[Qwen3 Technical Report](https://arxiv.org/abs/2505.09388)：模型配置、Thinking 与工具调用能力背景。
- [Cyber-Zero](https://arxiv.org/abs/2508.00910)、[Cybench](https://cybench.github.io/)：安全领域真实模型实验及任务分级参考。
- [Pi](https://github.com/badlogic/pi-mono)、[mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent)、[Qwen-Agent](https://github.com/QwenLM/Qwen-Agent)：轻量 Agent、工具适配与上下文设计参考。
- [Agent Skills Specification](https://agentskills.io/specification)：Skill 资源组织与渐进式披露。
- [FastAPI](https://fastapi.tiangolo.com/)、[SQLite WAL](https://www.sqlite.org/wal.html)、[MDN SSE](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events)、[Vue](https://vuejs.org/)、[Playwright](https://playwright.dev/)：服务、存储、事件流、Web 与测试实现参考。
