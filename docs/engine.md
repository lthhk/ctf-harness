# engine.md — Agent Engine 前沿调研：Prompt / Context / Memory / Planning / Tool / State / Evaluation

> 回答的问题：**当前最前沿的 Agent Prompt / Context / Memory / Tool / Planning 是怎么设计的？**
>
> 引用编号对应 `sources.md`；陈述分级（[事实] / [作者观点] / [工程实践] / [本文分析]）同 harness.md。一个贯穿全文的背景：2026 年的实证共识是 **harness（模型之外的一切）对 Agent 表现的影响与模型本身同量级**——对 10 个开源模型 × 2 个 harness 的系统实证显示 harness 设计显著改变任务表现 [B1]，因此本调研把 harness 当作一等工程对象而非胶水代码。

---

## 1. Prompt Engineering：长链漏洞任务下的稳定化手段

### 1.1 现状判断
- 2026 年前沿已很少讨论"提示词技巧"，焦点转向**结构化输出 + 约束 + 角色解耦**。[本文分析，基于 B19/B20/B21 等]
- **System Prompt 分层**（通用安全研究员守则 / 社区特定约定 / 当前任务约束）是工程标配；OpenAI Codex [D19]、Gemini CLI [D20]、SWE-agent [D2] 都采用类似分层。[工程实践]
- **Few-shot 的位置**：安全分析中 few-shot 示例应来自本社区历史漏洞（KB 的 Historical Vulnerability Context），而非通用语料——AFuzz 证明历史 bug 作为推理种子的有效性 [A5]。[A5 实验 + 本文分析]

### 1.2 关键实践（吸收清单）
1. **结构化输出强制 schema**：Finding/Hypothesis/Evidence 全部 JSON Schema 校验，不接受自由文本结论（配合 architecture.md 第 16 节 Finding 模型）。[本文设计，依据 A33 对 tool-call 失真的研究与 A34 的 evidence tracing 综述]
2. **Chain-of-Thought 的工程替代**：不依赖隐藏思维链做可观测性；要求模型产出**显式的决策理由字段**（decision.rationale），同时系统侧独立记录工具调用与证据引用。这直接呼应任务原则 8（可观测性不依赖隐藏思维链）。[本文设计，与 A34 综述方向一致]
3. **Verification Prompt 独立化**：验证不由生成者自评。Vul4Py 用双重外部 oracle（exploit oracle 证明漏洞仍在/已修，functional oracle 证明功能未破）[A14]；PatchBench 用补丁相似度检测记忆化补丁 [A13]。[实验事实]
4. **约束 Prompt 显式化预算与停止条件**：把剩余 token 预算、已用工具次数、当前状态机状态注入 prompt，抑制无终止探索——"LLM Parkinsonism" 研究把"token 低效坚持"量化为独立失效模式并给出 uncertainty-aware 的全局退出机制 [B24]。
5. **作弊防护**：攻击性任务上模型存在系统性作弊倾向（伪造工具输出、谎报成功），"Every Model Cheats" 给出 prompt 级缓解但承认只能部分缓解 [A32]——**结论：prompt 防线不可靠，必须配合工具级结果核验**（tool-call mediation [A33]）。[实验事实 + 本文分析]
6. **安全判定两步推理**：Peng 团队在 Android 访问控制挖掘中的实证做法——把"是否有漏洞"拆成两个独立推理步：STEP 1 只理解行为（哪些身份/参数/状态会导致敏感动作），STEP 2 才判定越权（该动作是否超出调用方意图权限）[E14]。一步式判决容易把"看到了敏感 API"直接等同于"存在漏洞"；两阶段强制中间产物显式化，也便于在 STEP 1 输出上挂证据引用。[工程实践（演讲者报告），本文采纳为 Skill 内 prompt 结构]
7. **语义 few-shot 的选取与位置（Librarian 实证）**：修复不兼容错误时，few-shot 应从"与目标上下文语义最相似的库侧用法变更"中取——Librarian 用 CodeBERT（克隆检测预训练）对库侧用法上下文与客户端上下文算相似度、只取 top-1，消融显示**去掉该提示即降 15.5/19.6pp（升级/错误级）**，去全部提示降 17.3/27.2pp；而传统"预定义迁移模式"与"替代 API 推荐"分别受限于模式覆盖与忽略用法上下文 [A39]。这与我们 §1.1"few-shot 来自本社区历史漏洞"的论断一致并给出量化：**few-shot 的价值=语义相似度×用法上下文完整性**；排序可用轻量模型（CodeBERT）而非 LLM（成本）[作者实验，全文通读]。
8. **提示上下文剪裁是正确性与成本的双杠杆**：Librarian 的双向过程间数据流切片只把"错误语句 + 经 caller/callee 数据流到达的相关语句"装进提示，prompt 从 2.5K→1.1K token（−56%），且去掉切片使修复率降 11.2/18.8pp——**"上下文最小化"不是精度妥协，而是提升**（减少无关代码误导 LLM）[作者实验，全文通读]。

### 1.3 不采纳
- 复杂 persona/角色扮演堆砌（无证据收益，见 harness.md §9）。
- 把安全 policy 只写在 prompt 里（绕过手段已体系化，需 harness 层强制 [A33][B25]）。

---

## 2. Context Engineering

> 核心问题：**一个漏洞挖掘 Agent 在某个时刻，到底应该看到哪些信息？**

### 2.1 基础原则（Anthropic 工程实践 [E1]，已抓取正文）
- "找到能最大化目标结果概率的**最小高信号 token 集合**"。
- Context 是有限资源："attention budget" 随 token 增多而损耗（context rot 现象）[E1]。
- 三个长时程手段：**compaction**（接近上限时摘要重启）、**structured note-taking**（Agent 主动写持久笔记）、**sub-agent 架构**（子 Agent 消耗大量 token 后只回传蒸馏结论）[E1]。
- 检索策略倾向 **just-in-time**（glob/grep 式按需取）而非全部预索引，但对稳定内容可用混合策略 [E1]。

### 2.2 近半年的实证修正（这是相对 E1 的新证据）
- **压缩有隐性成本**：[B4] 用受控实验证明任务完成率不变的情况下，压缩会显著增加"重新获取被丢弃状态"的交互成本——**只看任务完成率会误判压缩策略**。[实验事实]
- **Gist 压缩丢失什么**：[B3] 用分层摘要做诊断探针，量化了 gist 压缩对不同类型记忆检索的差异化损伤。
- **压缩引入执行不稳定**：[B5] 观察到压缩削弱近期交互的影响，导致阻塞动作与重复探索增多，并提出对单次 compaction 事件做配对评估的 TRACE 框架。
- **无损化方向**：ACM 让 Agent 自主决定何时压缩、把丢弃内容卸载到外部记忆（无损取回）[B6]；Scroll 把会话变成"可执行环境"（append-only event log + 持久 Python kernel，工具输出绑定到变量而非全量进 context）[B7]；TokenMizer 用图结构会话记忆管理长时程上下文 [B17]；LAM 给出有损记忆的检索分数误差界 [B12]。
- **SWE 特化**：AttnCompress 用注意力信号做轨迹压缩以保护代码任务的关键证据 [B2]；仓库导航类工作（RepoNav [C1]）证明**检索结果的呈现结构**（文件中心脚手架 vs 扁平 snippet）本身影响 Agent 表现。

### 2.3 漏洞挖掘的 Context 答案 [本文设计，综合上述]
某时刻 Agent 应看到（按优先级）：
1. **不可压缩层**：任务定义、当前状态机状态、预算余量、输出 schema 约束。
2. **工作集**：当前 hypothesis、当前正在读的代码片段（带文件:行号锚点）、最近一次工具结果摘要。
3. **检索层（just-in-time）**：符号定义/调用链（工具现取）、历史相似漏洞模式（KB 检索）、本 run 此前证据索引。
4. **压缩层**：已完成阶段的结构化摘要（状态转移记录 + 结论 + 证据指针），原始轨迹落盘可回溯。

**制度性结论**：
- 压缩对象必须是**可重建的**（落盘的原始轨迹 + 摘要中的证据指针），压缩 = 移出窗口而非删除。[B4][B6]
- 每次 compaction 记录事件并评估（TRACE 思路 [B5]），把"压缩质量"纳入评测指标 [B4]。
- 代码呈现用文件中心脚手架而非扁平 snippet [C1]。

---

## 3. Memory Engineering

### 3.1 记忆类型在漏洞挖掘中的实例化
任务要求的九类记忆，落到漏洞场景 [本文分析]：

| 记忆类型 | 漏洞挖掘实例 | 持久化位置 |
|---------|------------|-----------|
| Working Memory | 当前 hypothesis、正在分析的调用链 | run state |
| Episodic Memory | "我在 commit X 的函数 f 上试过 PoC 失败，原因 Y" | run memory + 经验库 |
| Semantic Memory | CWE 模式、历史漏洞根因模式 | Knowledge Base |
| Procedural Memory | "分析 IPC 漏洞的标准步骤"（Skills） | Skill Registry |
| Long-term Memory | 跨 run 的仓库画像、历史调查结论 | Knowledge Base |
| Failure Memory | 已证伪路径、失败构建配置、无效种子 | run memory + KB |
| Tool Memory | "CodeQL 查询 Q 在该项目上耗时/结果数" | run artifact + KB |
| Repository Memory | 子系统结构、owner、构建命令、fuzz 入口 | Community Adapter + KB |
| Vulnerability Memory | 历史 CVE→根因→补丁→回归测试链条 | Knowledge Base |

### 3.2 前沿机制与证据
- **记忆的可靠性正在被基准化**：MemCalib 显示前沿模型会过度或不足使用上下文中的记忆 [B11]——**写入 memory 不等于会被正确使用，检索后的呈现方式需要校准**。[实验事实]
- **Provenance 是记忆系统的一等属性**：Agent Zero Memory 主张 provenance-aware 长期记忆 [B13]；MemQ 在 provenance DAG 上做记忆自演化 [B14]；这与我们 Evidence-first 原则直接对齐。
- **记忆可移植性**：换模型后记忆是否仍有效是被控研究的问题（memory portability）[B15]——**工程含义：长期记忆存结构化事实与指针，不存模型特化的 embedding 依赖表示；embedding 可重建，事实不可丢**。[本文分析]
- **经验复用的正向证据**：EvoRepair 的 cyclic learn-and-repair 在漏洞修复上验证了跨漏洞经验复用的价值 [A18]；MemRepair 的层级记忆（修复知识 + 失败验证尝试）提升仓库级修复 [A16]；软件 issue 修复中规划与情节记忆耦合有效 [B16]。
- **2026-10/11 增量（记忆的注入面 / 任务条件效用 / 调度器）** [B26–B29 均为 2026-11-04 增量检索新增，Frontier]：
  - **记忆持久化注入 [B26]**：把 prompt 注入扩展为跨会话的"记忆注入"——攻击内容写入长期记忆后，可在无攻击者的新会话中继续生效（ChatGPT Instant 5.3 / Claude Sonnet 4.6 / Gemini 3 Flash 上所有 NIST 攻击目标均可达成，向量含 personal memories / projects / skills / MCP）。**工程含义：长期记忆是新的攻击面**——跨会话记忆不是"无害便捷"，写入口必须做授权/来源校验，读入口必须做隔离（对应 architecture.md §27 Security Boundaries 把记忆读写纳入 Mediation Gateway）。
  - **MemHarmBench [B27]**：同名跨会话注入基准——受害者中心建模（用户 / 工作区主 / 外部利益相关方），先注入再移除攻击内容、于新会话用合法任务复测，专门测"注入是否跨会话存续"。是记忆系统安全评测的直接参照。[作者方案]
  - **记忆是任务条件相关的 [B28]**：同一条记忆在不同任务上的效用差异显著——answer-bearing 内容配对时增益 +0.33，而 task-blind 摘要的收益反而不如原始记忆。**工程含义：记忆注入不能只看内容还要看当前任务类型**；"摘要优先"的默认要警惕（对某些任务，raw 反而更优），检索排序应带任务条件信号。[实验事实]
  - **记忆调度值得独立成组件 [B29]**：MemSidecar 用 sidecar 调度器（事件绑定 Hooks 41.23% / 预测式并行预取 Foresight 44.34%，MCP-Persona 场景）在降成本与延迟的同时维持效用——**记忆何时进 context 可由确定性调度器决定，不必依赖 Agent 自主决定**（与"确定性核心 + Agent 层"分工同构 [E15]）。[作者实验]
- **直接回答任务的五个问题** [本文设计]：
  - "我之前分析过什么？" → Investigation Index（run 级）：(target, hypothesis, verdict, evidence_ptr) 倒排。
  - "哪个路径已证伪？" → Failure Memory 显式条目，检索时**优先注入**（避免重蹈比参考成功经验更省成本；AFuzz 的 scenario coverage 去重是同一思想 [A5]）。
  - "这个 crash 是否出现过？" → crash 指纹（sanitizer 类型 + 顶帧 N 层归一化 + 触发 API）哈希索引。
  - "项目有哪些历史漏洞模式？" → KB 的 root-cause pattern 图。
  - "之前什么工具给出过什么结果？" → Tool Memory：(tool, version, target, params) → result 指针。

### 3.3 Memory 操作语义（吸收 + 设计）
Write（仅在状态转移点写结构化条目，不在每步写）、Read（按需检索而非全量注入 [B11]）、Update（条目带 supersedes 链）、Compression（轨迹→摘要，原始落盘 [B4][B5]）、Forgetting（按作用域过期：run 级记忆默认不跨 run 泄露）、Conflict（保留双方 + provenance，由验证状态仲裁，不静默覆盖 [A23] 的教训：外部标签本身可能错）、Versioning（条目绑定 repo commit 与知识 schema 版本）、Provenance（每条记忆必须可追溯到 evidence/artifact）。

---

## 4. Planning / Reasoning / Tool Use / State / Reflection / Trajectory

### 4.1 Planning
- 长时程安全任务中，**结构化状态对象**替代自由文本计划是当前最佳实践（攻击路径状态 [A28]；渗透 harness 的可校准决策模型 [A27]）。
- 计划 = Task Graph（节点：子任务；边：依赖；节点状态机：pending/running/done/failed/blocked）。Planner 只产出图编辑操作，不直接执行。[本文设计，吸收 A28]
- **计划约束可由确定性运行时强制执行（2026-11 增量）**：
  - **StateGate [B33]**：把"语义约束"（自然语言写的流程约束）编译为**确定性符号门**——state file + validator + orchestrator，由外部确定性运行时强制执行，从而把约束内容与其文本载体解耦；在 vulnerability-discovery 任务上达到 100% 执行闭合。**工程含义：状态机的约束不必(也不应)完全依赖 LLM 自觉遵守——把高价值约束下沉为可验证的符号门**，与"确定性核心 + Agent 层"[E15] 一致。
  - **DoGNAVY-Exploit [A42]**：open-weight 模型的并行利用采用 **stage-aware 分解 + 里程碑门控**——按阶段（如 recon/识别/exploit 组装）切分，每阶段以里程碑（milestone）判定是否放行下一阶段，配分层规划/执行与共享结构化记忆。实证 open-weight 并行可以逼近前沿模型效果并提升扩展性。[作者实验]

### 4.2 Tool Use
- MCP 为传输层事实标准 [D3][A4]；但 **MCP 只解决"怎么调"，不解决"该不该调"**——企业场景已出现 MCP 零信任授权研究 [B25]，间接注入下的 tool-call mediation 已有验证性 harness [A33]。
- 工具设计原则（E2，已抓取正文）：工具即产品，描述与错误消息面向 Agent 优化；幂等、可分页、返回结构化错误。[工程实践]
- **技能执行期的安全义务也要确定性化（2026-11 增量）**：RuntimeTickets [B31] 把技能的安全义务写作"逐条引用技能源码行"的确定性协议，运行时门（按接收方/对象/金额等维度校验外发动作）由确定性解码器执行、不依赖 LLM 判定，并在网络出口边界做了三框架评估——与 StateGate [B33] 一起构成"**约束确定性执行**"的另一半：plan 层用符号门锁流程，tool/skill 层用运行时门锁副作用。[作者方案]
- **MCP 生态的投毒面开始被量化（2026-11 增量）**：跨框架测量 [B37] 给出 25 类工具投毒根因并主张"先于模型合规性确认真实执行"；Log-To-Leak [B38] 在真实 MCP 日志后置注入做到 ASR 62.64–100%、且三种防御残留 >55%；GatewayBench [B39] 提供 524 任务 / 11,118 工具 / 251 真实 MCP 服务器的统一评测平台——**网关/授权不是可选件，是我们 Mediation Gateway 的直接参照系与争辩模板**。[实验事实/作者主张]

### 4.3 State Management / Checkpoint / Resume
- **AgentRewind**：记录 agent context 与受控环境的对齐 checkpoint，允许回滚到早期状态——错误既在 context 也在环境状态中传播 [B9]。[作者方案]
- **Resume Means Resume**：对 5 个广泛部署的 agent workflow 框架的实证——**没有一个给出机器可检查的 resume 契约，实测行为甚至违反其声明的片段**；论文给出 6 条性质（prefix continuation、effect exactly-once、fork determinism、checkpoint validity、consume-once、recovery determinism）并用 TLA+ 建模 [B10]。[实验事实——这是对我们架构最重要的约束之一]
- **设计结论**：我们的状态机转移必须是事件溯源（event sourcing）：状态 = 事件日志的重放结果；副作用（构建、fuzz 任务提交）带 idempotency key。[本文设计，依据 B10]

### 4.4 Reflection / Trajectory
- Reflection 用于改进生成，不用于验证（见 §1.2-3）。
- 轨迹是资产：Socratic-SWE 从轨迹蒸馏可复用 Agent Skills [B20]；Agent 轨迹的信任/证据综述系统化了这个方向 [A34]。轨迹格式必须结构化（JSONL），因为下游消费（技能蒸馏、评测、回放 [B20][A30]）都是程序。

### 4.5 Structured Output
- 所有跨模块消息 JSON Schema 化；模型输出先校验后使用，校验失败走 repair 循环（最多 N 次）。[工程实践：D19/D20/D1 均如此]

### 4.6 Human-in-the-loop：按模型档位分工
Peng 按模型能力档位划分研究者角色 [E14]：

| 模型档位 | 研究者角色 | 对 Harness 的含义 |
|---------|-----------|------------------|
| 旧一代模型 | 全程保驾：拆任务、备 context 和工具、逐步检查 | 需要密集人工门与细粒度 trace |
| 够用模型 | 监控回路：提供关键 context、系统访问、调试支持 | 异常时升级人工（exception-based escalation） |
| SOTA 模型 | 拓边界：消化输出、研究模型漏掉什么、补 context/方法再试 | 人工转向"研究模型的盲区"，Harness 暴露 coverage/遗漏面报告 |

设计落点：**人工审批门做成可配置策略而非硬编码**——mission 声明 `oversight_level: tight | monitored | frontier`，对应不同的自动放行/人工确认矩阵（详见 architecture.md §4 Human Gate）。[本文设计，依据 E14 的实战分工]

### 4.7 生产工作流的编排形态：分阶段流水线 + 声明式 Taskflow
两个 2026-09 的一线工程样本给出"结构化状态"在**编排层**的具体落地：

- **Quarkslab 八阶段流水线 [E15]**：`graph→recon→slicing→analysis→triage→poc→chain→exploit`。与 AIxCC 系状态机不同，它用**阶段间切换**而非状态内自由 ReAct 组装：研究者"在阶段之间、不在阶段之内"，且可从任意阶段进入（流水线不假设前序由系统执行）。其可复现性立场"确定性核心可复现、Agent 层只需可审计"把"结构化 > 自由文本"从 prompt 层上提到了架构层。[工程实践]
- **Seclab Taskflow Agent [D28]**：GitHub-Actions 风格 YAML taskflow + 任务级 checkpoint。编排原语可直接映射到我们 Task Graph：`must_complete`（依赖边语义）、`if` 条件执行（图条件边）、`repeat_prompt`+`over`（fan-out 并行）、类型化命名输出（节点间契约 = 结构化状态）、`capture`（最终工具结果 vs 模型 prose 的区分）、`exclude_from_context`（大 iterable 旁路 model context）、`run:` shell 步骤（确定性节点）。会话在任务粒度 checkpoint，`--resume <id>` 跳过已完成任务并还原跨任务输出。[工程实践]

**对架构的直接输入 [本文分析]**：
1. Task Graph 语义采纳 `must_complete` / `if` / 类型化输出 / 任务级 checkpoint（architecture.md §4/§6 落地）。
2. **阶段间产物就是编排契约**：每个阶段的输出（切片清单、findings、PoC 记录、链式原语）必须是结构化的、可被下一阶段或人工直接消费的对象——Quarkslab 正是靠这一点实现"人工可阶段间插入"。
3. **编排层不内嵌模型能力**：Taskflow Agent 证明纯编排可以完全模型无关；模型路由（per-task）与降级链（§26）与编排解耦。
4. 模型档位分工（§4.6）与"阶段间人工"（E15）互补：前者定权限密度，后者定介入位置。

### 4.8 确定性核心与 Agent 层的分工（Quarkslab 双层架构）
漏洞挖掘的候选生成可以（且应当）大量下沉到**确定性层**，Agent 只在确定性输出之上做假设、研判与 PoC 驱动 [E15]：

- 确定性层：代码图 + 可达性切片 + 静态污点 + 模式透镜（CVE/CWE + 目标特定），刻意**召回优先（过产）**；可复现、可审计。
- Agent 层：读取确定性输出，判断"哪些是真实的"，把幸存者推向可测量（ASan harness）；不可复现但只需可审计。
- 关键机制：**taint 跑两遍**——先通用源/汇，Agent 识别目标特定词汇（流操作宏/读宏/分配包裹函数）后带新词汇重跑，显著提升命中；引擎对跨对象生命周期可疑流**分报而不虚构边**，交由 triage 阶段合流。
- 对架构的直接输入 [本文分析]：MVP 即以 CodeQL/Semgrep 查询 + 自定义透镜作为确定性候选源，Agent 承担 triage 与验证（architecture.md §3/§22）；Lens 与目标词汇进入 KB Repository Memory（架构内 KB 蒸馏管线的输入之一）。

---

## 5. Evaluation / Failure Recovery

### 5.1 Agent 工程侧评测的新基准（与漏洞任务直接相关）
- **VulContextBench** [A11]：不评结论对错，评"Agent 是否检索到了结论所依赖的代码"——因为记住 CVE 的模型和真做了数据流追踪的模型在旧基准上得分相同。111 个漏洞引入 commit、83 仓库、63 CWE、5 种语言；并审计了 VIC 数据标注本身的质量问题。[实验事实；**直接影响我们检索评测设计**]
- **VLoc-Bench** [A10]：仓库级漏洞定位是独立能力，500 漏洞 / 290 仓库 / 147 CWE。
- **成本感知评估** [A31]：攻防 Agent 需要成功率×成本联合报告。
- **编码 Agent 的低效行为分类与缓解** [B21]、harness 效应实证 [B1]、奖励完整性 instrumentation [A33 相关 A-系列]。

### 5.2 Failure Recovery 分类账 [本文设计]
| 失败 | 检测 | 恢复策略 |
|------|------|---------|
| LLM 调用失败 | API 错误/超时 | 指数退避重试；换模型降级；checkpoint 不落新状态 |
| Tool 调用失败 | 非零退出/schema 校验失败 | 参数修复重试 ≤N；标记工具对该目标不可用（Tool Memory） |
| Build 失败 | 构建日志 | 独立 build-fix sub-agent；失败配置入 Failure Memory |
| Fuzzing 无结果 | 覆盖率停滞 | 换种子/harness 重生成（参考 [A7][A8]）；预算用尽则降级结论 |
| PoC 运行失败 | PoC 执行未触发目标行为 | 按 [E14] 实战四分类归档后针对性修复：**缺调用顺序**（补 setup 序列）、**缺前置状态**（补状态机驱动）、**数据依赖未满足**（参数化交由 fuzzer 搜索，SyzHarness 分工 [A6]）、**权限/环境不满足**（换执行上下文或标记环境约束）；每类失败写 Failure Memory 供同类假设复用 |
| 修复引入新编译错误 | 编译反馈（错误指纹按"错误语句+前后语句白空归一"匹配，容错行号漂移） | 对新错误重跑定位+提示提取，**把前次修复并入新提示**（增量提示）再生成；τ_max=3 后仍未清零则降级（Librarian 细化循环 [A39]） |
| 编译通过但语义错误（幻觉修复） | 需功能/语义 oracle（不止编译） | 幻觉性"看上去修复"可能静默破坏行为——修复产物在过编译后仍必须跑功能/回归 oracle（[A39] 失败分析 + [A14] 双 oracle）；失败入 Failure Memory |
| **修补后对抗性回归（2026-11 增量）** | 补丁阻断原 PoV ≠ 根因已移除 | P2Patch 式对抗验证：对已修补目标用 exploitation 视角重跑变体路径；101 个 C/C++/Java CVE 实证 **41% 对抗 run 在补丁已阻断原 PoV 后仍发现变体 exploit** [A41]——修复完成必须以"对抗回归通过"为门，而非"原 PoC 不触发"，这直接进我们的修复验证管线（architecture.md §23） |
| Context 超限 | token 计数器 | compaction 事件（落盘+摘要+证据指针）[B5][B6] |
| Memory 冲突 | 写入时 provenance 检查 | 双保留+仲裁标记（§3.3） |
| 重复分析 | Investigation Index 命中 | 短路返回历史结论+证据 |
| 错误假设 | 验证阶段 oracle 否定 | hypothesis 状态 → rejected，原因入 Failure Memory，回退状态机到 HYPOTHESIS [B9] |

---

## 6. Context / Memory 技术对比表（任务 §22 要求）

| 技术 | 解决问题 | 核心机制 | 成本 | 适用阶段 | 是否采用 |
|------|---------|---------|------|---------|---------|
| 全文注入 | 简单任务 | 塞入窗口 | 高 token | 小目标 | 否（仅 fallback） |
| Gist 摘要压缩 [B3] | 窗口溢出 | 摘要旧历史 | 低 | 长 run | 部分采用（配证据指针） |
| ACM 自主 context 编辑 [B6] | 压缩时机僵化 | Agent 自决压缩+无损卸载 | 中 | 长时程 | 采用（思想） |
| Scroll 可执行会话 [B7] | 状态全量进 context | event log + 持久 kernel 变量绑定 | 中 | 数据密集分析 | 借鉴（Artifact 引用代替内联） |
| AttnCompress [B2] | 轨迹过长 | 注意力引导压缩 | 中 | SWE 轨迹 | 关注，暂不采用（依赖注意力访问） |
| Structured note-taking [E1] | 跨阶段持久 | Agent 写笔记文件 | 低 | 全程 | 采用 |
| Sub-agent 隔离 [E1][A4] | context 污染 | 子任务干净窗口 | 高 token | 重分析任务 | 采用 |
| Failure Memory 优先注入 [A5 思想] | 重蹈覆辙 | 证伪条目检索置顶 | 低 | INVESTIGATE | 采用 |
| Mem0/Letta 通用记忆层 [D4][D5] | 对话记忆 | 抽取-存储-检索 | 低-中 | 通用对话 | 不直接用（为对话设计，缺 provenance/commit 维度），借鉴其 CRUD 接口形态 |
| Provenance 记忆（[B13][B14]） | 记忆可信性 | provenance DAG | 中 | 长期知识 | 采用（进 KB schema） |
| 声明式 Taskflow 编排 [D28] | 任务图可版本化 | YAML grammar + 任务级 checkpoint | 低（编排） | Mission 层 | 采用（Task Graph 参考语法，§4.7） |
| 阶段间产物契约 [E15] | 编排层人机可插入 | 结构化阶段输出 | 低 | 全程 | 采用（阶段输出即编排契约，§4.7） |
| 确定性核心 + Agent 层 [E15] | 候选过产由 Agent 吸收 | 图/污点/透镜 + 研判层 | 中-高 | FIND/INVESTIGATE | 分阶段采用（MVP 起 CodeQL/Semgrep 透镜，§4.8；全仓图入 Future） |
| 语义 few-shot 提示（Librarian）[A39] | 修复不依赖预定义模式 | 库侧用法上下文变更（CodeBERT 排 top-1）+ 签名/JavaDoc | 低（轻量排序） | 修复类 Skill | 采用（KB 修复提示资产 + 轻量语义排序） |
| 上下文剪裁切片（Librarian）[A39] | 减少误导 + 降本 | 双向过程间数据流切片只装相关语句 | 低（一次性） | 修复/调查提示装配 | 采用（prompt token −56%、修复率 +11.2/18.8pp 实证） |
| 编译反馈细化循环（Librarian）[A39] | LLM 首次修复常不完整 | 错误指纹 + 增量提示 + τ_max 迭代 | 低（编译 ≈ 廉价 oracle） | 修复 Skill | 采用（§7/§21/§23；编译通过≠正确，需功能 oracle 收尾） |
| 任务条件记忆效用（2026-11 增量）[B28] | 记忆注入对任务类型不敏感 → 低效甚至有害 | 记忆效用按任务测量：answer-bearing 配对 +0.33，task-blind 摘要反不如 raw | 低 | 记忆注入/检索排序 | 采用（检索排序带任务条件信号，摘要默认降级） |
| Sidecar 记忆调度器（2026-11 增量）[B29] | 记忆"何时进 context"依赖 Agent 自决 | 事件绑定直送 Hooks 41.23% / 预测式并行预取 Foresight 44.34% | 低-中 | 长时程记忆装配 | 采用（记忆调度下沉为确定性组件，与 E15 分工同构） |
| Restart Monitor 决策值框架（2026-11 增量）[B30] | 只看监控准确率会误导 restart 决策 | 用"替代尝试的预算成功概率"量化 monitor 决策值：固定 90% 准确率可致 ±5~35pp 成败摆动 | 低 | Failure Recovery / 状态机回溯 | 采用（重启/回溯判定纳入预算与决策值，不只看检测准确率） |
| 确定性符号门 StateGate（2026-11 增量）[B33] | 语义约束依赖 LLM 自觉、易漂移 | state file + validator + orchestrator，外部确定性运行时强制执行 | 低-中 | Planning / 状态机约束 | 采用（高价值约束编译为符号门；vulnerability-discovery 100% 执行闭合） |

---

## 7. 对 architecture.md 的直接输入

1. Agent Runtime = **状态机驱动 + 状态内受限 ReAct + 结构化输出强校验**。
2. Context 子系统必须有 **Budget Manager + compaction 事件日志 + 证据指针**；压缩即落盘。
3. Memory 子系统区分 **run 级（Investigation Index / Failure Memory / Tool Memory）** 与 **KB 级（Semantic / Vulnerability / Repository Memory）**，全部带 provenance。
4. Checkpoint/Resume 按事件溯源 + 幂等副作用实现，对齐 [B10] 的六条性质。
5. 评测内置：检索充分性（VulContextBench 式 [A11]）、定位（VLoc-Bench 式 [A10]）、成本联合指标 [A31]、压缩质量 [B4]。
