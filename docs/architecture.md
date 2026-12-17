# architecture.md — Agentic Vulnerability Research Harness 架构设计

> 回答的问题：**基于 harness.md / engine.md 的调研，我们具体应该实现什么？**
>
> 本文档目标读者是接手实现的工程师。所有模块给出 Purpose / Input / Output / State / Failure Modes / Retry。引用的调研结论以 [编号] 指向 `sources.md`。
>
> 系统代号：**AVR-Harness**（Agentic Vulnerability Research Harness）。

---

## 1. Design Goals

| 目标 | 验收标准 |
|------|---------|
| G1 社区无关核心 | 新增一个社区 Adapter 不需要改动 Core 的任何模块（仅以插件形式注册） |
| G2 证据驱动 | 任何 `finding` 处于 `validated` 及以上状态时，必须挂接至少一条工具级 evidence（构建产物/fuzz crash/测试失败/PoC 执行记录），仅 LLM 陈述的 finding 永远不能离开 `candidate`/`suspected` 状态（依据 [A4][A13][A14][A32]） |
| G3 可复现 | 给定 `task.json + repo commit + environment digest + tool versions + agent config`，同一路径可重放（对齐 [B10] 的 resume 六性质） |
| G4 长时间运行 | 单 mission 支持天级运行；任意时刻 kill 后 resume 不重复已完成的副作用 |
| G5 可观测 | 能回答：为何调用该工具 / 当时 context 是什么 / 为何产生该 hypothesis / 哪些证据使 finding 晋升（不依赖模型隐藏思维链） |
| G6 知识沉淀 | 每次 run 结束产出 KB 更新（根因模式、证伪记录、仓库画像），下次 run 可检索到（差异化目标，调研发现发现侧普遍缺失 [harness.md §8-8]） |
| G7 产能导向 | 研究者注意力是稀缺资源：机器层（确定性核心 + Agent 过滤 + 证据闸门）负责吸收宽搜索的噪声，让研究者"只看到幸存者"；产出含注意力/成本类指标（curl 赏金关闭的反面教训 [E15]） |
| G8 阶段间人机协同 | 流水线任一阶段可独立运行/进入，不假设前序阶段由系统执行；人工可在阶段之间插入或接管（exploit 阶段尤其如此，[E15]） |

## 2. Design Principles

直接采用任务原则并给出实现落点：

1. **Community-Agnostic Core** → Core 不得 import 任何 `adapters/*`；反向依赖（Adapter 实现 Core 定义的接口）。
2. **Adapter-Based** → `CommunityAdapter` 接口（§19）是唯一社区接触面。
3. **Tool-Agnostic** → Tool 经 `Tool Registry` 以 JSON Schema 契约注册，Agent 只见契约不见实现（MCP 仅作为其中一种 transport [D3]）。
4. **Evidence-First** → Evidence 是独立实体，有 schema、有 store、有 provenance 链（§17）。
5. **Candidate ≠ Vulnerability** → Finding 生命周期状态机强制隔离（§16）。
6. **Reproducible** → `run_manifest.json` 记录五元组（task/commit/env/tool versions/agent config）。
7. **Long-running** → 事件溯源状态 + 幂等副作用（[B10]）。
8. **Observable** → 结构化 `decision.rationale` + 全量 trace（§25）。
9. **Structured** → 一切跨模块状态 JSON/JSONL。
10. **Evidence Provenance** → `Knowledge → Source → Repo → Commit → File → Line` 链强制存在（KB 设计）。
11. **确定性过产 + Agent 吸收** → 候选生成大量下沉到确定性核心（图/污点/透镜），刻意保召回；Agent 层负责过滤与研判，两者职责分离（依据 [E15]）。
12. **Taskflow-as-Code** → 任务图是声明式、可版本化、可 lint 的资产（引用 [D28] 的 YAML taskflow 为参考语法）；任务图语义含 `must_complete`/条件边/类型化输出。

## 3. System Architecture

对任务给出的八层参考结构做了三处修改，理由如下：
- **在 Tool Layer 与 Runtime 之间插入 Mediation Gateway**：间接 prompt injection 下工具调用需要意图一致性校验 [A33][B25]；原结构无此层。
- **Artifact/Evidence Store 上移到与 KB 平级并贯穿所有层**：证据由 Build/Fuzz/Test 各层直接写入，不是最底层沉淀（OSS-CRS 式基建耦合教训 [A1]）。
- **Community Adapter 横向切入而非纵向成层**：它向 Registry 注册社区特定 Tool/Skill/数据源，不成为调用链中的一跳。
- **增补 Deterministic Core / Lens 层**：2026-09 的生产工作流实证（Quarkslab [E15]）表明"确定性核心（代码图 + 静态污点 + 模式透镜）刻意过产、Agent 层吸收噪声并驱动 PoC"是控制研究者注意力的有效分工——把"候选生成"从纯 LLM 任务改为"确定性优先 + LLM 研判"。MVP 阶段以 CodeQL/Semgrep + 自定义透镜落实，全仓代码图与静态污点引擎入 Future（§32）。
- **增补 Slice 维度**：以可达性收敛"工作集"作为检索与调查的一级单元（"没有 Agent 能在整个仓库范围内良好推理" [E15]）；切片贯穿 UNDERSTAND→HYPOTHESIS→INVESTIGATE。

```mermaid
flowchart TD
    U[User / Research Task] --> ML[Mission Layer<br/>mission.json · Task Graph · Budget]
    ML --> ORCH[Agent Orchestrator<br/>State Machine · Scheduler · Checkpoint]
    ORCH --> RT[Agent Runtime<br/>Context Manager · Memory · LLM Gateway]
    RT --> SK[Skill Layer<br/>Skill Registry · 7 Skill Families]
    SK --> MG[Tool Mediation Gateway<br/>schema 校验 · 意图校验 · 配额]
    MG --> TL[Tool Layer<br/>Tool Registry · repo/build/analysis/fuzz/debug/kb]
    TL --> SBX[Sandbox Runtime<br/>容器 · 资源限制 · 网络隔离]
    SBX --> AS[Artifact & Evidence Store<br/>runs/ · evidence · findings]
    RT --> AS
    AS --> KB[Vulnerability Knowledge Base<br/>Doc Store · Vector · Symbol/Code Graph · Domain KG]
    KB --> RT
    DC[Deterministic Core / Lens<br/>代码图 · 可达性切片 · 静态污点 · 模式透镜] -.候选与证据.-> AS
    DC -.查询图/切片.-> KB
    MG -.目标词汇反馈.-> DC
    ADP[Community Adapters<br/>OpenHarmony · Linux · Debian · AOSP] -.注册工具/技能/数据源.-> TL
    ADP -.注册检索源.-> KB
```

**Deterministic Core 的职责边界**（依据 [E15]，M37/M38/M46）：它产出的是**候选与可复现证据**——代码图索引（含解析函数指针的合成边）、`slice_by_reachability` 工作集、静态污点（两遍：通用源/汇 + Agent 提供的目标词汇）、模式透镜结果。Agent Runtime 消费这些输出做假设、研判与 PoC 驱动；**确定性核心不产出"判决"**。MVP 中该层由 `static.codeql_query`/`static.semgrep_scan` + `graph.reachable` + `lens.apply` 承担（§10/§31），全仓图索引与自建污点引擎延后（§32）。

## 4. Module Architecture

| Module | Purpose | Input | Output | Dependencies | State | Failure Modes | Retry Strategy |
|--------|---------|-------|--------|--------------|-------|---------------|----------------|
| Mission Manager | 把用户任务编译为 Task Graph + 预算 | task.json | mission.json, task graph | KB（历史调查查重） | mission.json | 目标不可构建/不在适配范围 | 人工确认或降级范围 |
| Orchestrator | 状态机推进、调度、checkpoint | state events | state transitions, sub-agent 派生 | State Store, Scheduler | state.json + event log | 死循环/预算耗尽 | 状态回退、dead-end 检测后剪枝 |
| Agent Runtime | 状态内 ReAct 循环、LLM 调用、结构化输出校验 | assembled context | decision + tool call requests | Context Manager, LLM Gateway | context/, decisions/ | LLM 失败/输出 schema 违规 | 退避重试 ≤3；repair 提示 ≤2；其后 fail state |
| Context Manager | 预算分配、装配、压缩 | 各层 context 源 | assembled context, compaction events | Memory, KB, Artifact Store | context/ | 超预算 | 压缩（证据指针化） |
| Memory Manager | run 级记忆 CRUD + 检索 | memory ops | memory entries | Artifact Store | memory/ | 冲突 | 双保留 + 仲裁标记 |
| Skill Registry | 技能注册与实例化 | skill name + params | skill execution plan | Tool Registry | skills registry | 技能前置不满足 | 拒绝并说明缺失工具 |
| Slice Manager | 以可达性收敛调查工作集 | entry point(s) + commit | slice 对象（文件/函数/调用边子集）+ 缓存键 | Deterministic Core, KB | slices/ | 入口过宽（工作集>预算） | 分层收敛（先子模块再函数）或降级全文件列表 |
| Deterministic Core / Lens | 确定性候选与证据生成（图/污点/透镜）+ **库侧修复提示提取**（签名变更/弃用 JavaDoc/用法上下文变更对） | repo graph / lens pack / taint spec / (库×版本对×API) | 候选 findings + 证据（SARIF/taint 路径）+ fix_hint 资产 | KB, Sandbox | core_results/ | 透镜误喷（噪声）；shadow API 重度重构下映射失配 | 透镜噪声由 Agent/triage 层吸收，不进 finding 主队列（§22）；提示提取失败则降级为仅有签名/无提示（Librarian 模式 [A39]） |
| Tool Mediation Gateway | 调用校验与配额 | tool call request | 放行/拒绝/降权 | Policy Engine | tool_calls/ | 意图不匹配 | 拒绝 + 记录 security event |
| Tool Registry / Executor | 工具契约与执行 | 校验后的调用 | tool_result.json + artifacts | Sandbox | tool_calls/, artifacts/ | 超时/崩溃 | 按工具 retry_policy |
| Sandbox Runtime | 隔离执行构建/fuzz/调试 | tool exec spec | 执行结果 | 容器运行时 | 无（临时） | 资源超限 | kill + 资源事件 |
| Artifact & Evidence Store | 大对象与证据持久化 | artifacts, evidence | 引用 ID | 文件系统/对象存储 | runs/ | 磁盘满 | 告警 + 暂停非关键写 |
| Knowledge Base | 长期知识与检索 | ingest 条目 / 查询 | Evidence Pack | 各索引 | kb/ | 索引损坏 | 从 artifact 重建 |
| Community Adapter | 社区特定能力注册 | adapter manifest | tools/skills/parsers | Core interfaces | adapter config | 社区源不可用 | 缓存 + 显式降级 |

**Human Gate（跨模块横切职责）**：人工介入做成策略化审批门而非硬编码，门的密度由 mission 的 `oversight_level`（tight / monitored / frontier，按模型档位设定，依据 [E14] 的人机分工实证）决定。固定不可关闭的三道门：①Mission 启动前确认攻击面与 threat model；②finding 晋升 `confirmed` 前人工抽审证据链；③对外披露/提交社区前人工 sign-off（对接 OpenHarmony 安全响应流程 [E6]）。所有门的裁决记录进 decision trace（§25），可回答"谁批准了什么、依据哪些证据"。**阶段间可进入性**（G8，[E15]）：流水线的每个阶段都可被人工独立调用或接管——切片清单、findings、PoC 记录、链式原语都是阶段间结构化契约（§15），不假设前序阶段由系统执行；exploit 阶段另设人控门（§7 exploit 族）。

## 5. Agent Architecture

```mermaid
flowchart LR
    subgraph Runtime[Agent Runtime - 单个状态内]
        OBS[Observe<br/>state + 上次 tool result] --> ASM[Context Assembly<br/>Context Budget Manager]
        ASM --> REASON[Reason<br/>结构化 decision 输出]
        REASON -->|需要信息| TC[Tool Call Request]
        REASON -->|阶段完成| EXIT[State Exit Proposal<br/>+ 产出物 + 证据]
        TC --> MED[Mediation Gateway]
        MED --> RES[Tool Result<br/>Observation]
        RES --> UPD[Update State<br/>memory write · finding 更新]
        UPD --> OBS
    end
    EXIT --> ORCH[Orchestrator 状态机仲裁]
```

决策输出强制 schema（每步）：

```json
{
  "decision_id": "D-0412",
  "state": "INVESTIGATE",
  "rationale": "函数 X 的 length 字段来自 IPC 反序列化且无上界检查，疑似整数溢出导致堆溢出；需确认调用方",
  "action": {"type": "tool_call", "tool": "symbol.callers", "params": {"symbol": "X", "depth": 2}},
  "hypothesis_refs": ["H-007"],
  "budget_check": {"tokens_used": 182300, "tokens_budget": 400000}
}
```

要点：
- **rationale 是结构化字段而非思维链**（原则 8；[A34]）。
- 每步带 `budget_check`，Context Manager 据此触发压缩（engine.md §2）。
- LLM 不直接执行工具——产出请求，经 Mediation Gateway 仲裁（[A33]）。

## 6. State Machine

```mermaid
stateDiagram-v2
    [*] --> INIT
    INIT --> RECON: repo 就绪
    RECON --> UNDERSTAND: 仓库画像完成
    UNDERSTAND --> HYPOTHESIS: 目标清单完成
    HYPOTHESIS --> INVESTIGATE: hypothesis 队列非空
    INVESTIGATE --> VALIDATE: candidate finding 产生
    INVESTIGATE --> HYPOTHESIS: 证伪 / 队列补充
    VALIDATE --> TRIAGE: 有工具级 evidence
    VALIDATE --> INVESTIGATE: oracle 否定(记 Failure Memory)
    TRIAGE --> VERIFY: 根因+影响初判
    TRIAGE --> CHAIN: 存在 ≥2 个 validated 原语(可选, mission 开启)
    CHAIN --> VERIFY: 原语组合已可测量
    CHAIN --> TRIAGE: 组合被证伪 / 原语降级
    VERIFY --> KNOWLEDGE_UPDATE: validated / rejected 结论稳定
    TRIAGE --> INVESTIGATE: 需补充调查
    KNOWLEDGE_UPDATE --> HYPOTHESIS: 仍有预算与队列
    KNOWLEDGE_UPDATE --> DONE: 队列空或预算尽
    DONE --> [*]
    INIT --> FAILED: 不可恢复错误
    RECON --> FAILED
    INVESTIGATE --> FAILED: 连续 N 次状态内失败
    FAILED --> RECON: 人工/策略触发 resume
```

**CHAIN（原语链式组合，依据 [E15] 的 chain 阶段）**：mission 通过 `enable_chaining` 开启时，对至少两个 **validated** 原语（如"可控盲写"+"信息泄露"）做组合分析：先各自复核利用前提，再建模组合能否形成更强原语（如 RCE 前提），产出 `chain_record`（组合图 + 各步证据引用 + 人工确认点）。**只对 validated 集群进链**（[E15] 的硬性边界，M39）；链式分析不改变各 finding 自身状态。

**Exploit 阶段**（可选，mission `enable_exploitation`）：采用独立 exploit harness（自己的 Skill/预算/知识包 + 逐门验证），每步以"期望属性被测量到"为成功标准，而非"模型认为可行"；步进失败可回退（§7 exploit 族）。Quarkslab 实证中该阶段发生 2 次人工干预——人工介入点必须显式建模。[E15]

实现约束：
- **事件溯源**：每次转移追加 `state_events.jsonl`；`state.json` 是重放快照（对齐 [B10] 的 prefix continuation / recovery determinism）。
- **副作用幂等**：构建/fuzz 提交携带 `idempotency_key = hash(task_id, state, params)`；resume 时已完成副作用不重复（effect exactly-once）。
- **Checkpoint**：每个状态出口 + 每 K 个决策步写 checkpoint（context 摘要 + memory 游标 + 工具游标），支持 AgentRewind 式回滚到早期一致点 [B9]。
- **Dead-end / Loop 检测**：同一 (hypothesis, tool, params 摘要) 组合出现 ≥3 次 → 强制 replan；连续无新证据步数超阈值 → 触发全局退出评估（"LLM Parkinsonism" 的 uncertainty-aware exit [B24]）。
- **HYPOTHESIS 准入约束**：hypothesis 必须携带 `threat_model_refs`（entry_point + violated_goal，见 §15）；脱离威胁模型的"看起来像 bug"的猜想不允许进入 INVESTIGATE 队列（[E14] 失败复盘首因的制度化修复）。
- **切片先于假设**：HYPOTHESIS/INVESTIGATE 的工作单位是 Slice Manager 产出的可达性工作集；假设必须落在某个 slice 内（G8/M38）。
- **Budget 控制**：三级预算——mission 总 token/时长/算力；状态级子预算；单 sub-agent 预算。耗尽即优雅降级（KNOWLEDGE_UPDATE 后 DONE）。[A1][A31]
- **确定性符号门（2026-11 增量）**：高价值约束（状态机转移前提、阶段放行、外发副作用）编译为**确定性门**并从文本载体解耦——StateGate 的 state file + validator + orchestrator 符号门在 vulnerability-discovery 任务达 100% 执行闭合 [B33]（M62）；技能外发动作由**确定性运行时门**按接收方/对象/金额等维度校验、不依赖 LLM 判定（RuntimeTickets [B31]，M63）；并行子任务按**里程碑门控**放行下一阶段（DoGNAVY 的 stage-aware 分解 + 里程碑 [A42]，M62）。"门"从 Agent 的自觉遵守提升为外部运行时的强制约束，与"确定性核心 + Agent 层"[E15] 同构。

## 7. Skill Architecture

**结论（回答任务问题）：Skill = "提示词 + 工具组合 + 微型状态机"三者结合**，以声明式 manifest 描述。理由：纯提示词无法表达"构建失败则修复重试 ≤3 次"这类控制流；纯代码流水线失去 Agent 灵活性；AIxCC 系系统的有效单元都是这种混合体 [A4][A5][E10]。Agent Skills 的工程化（[D18]，2025-09 创建、178.8k stars）与安全审计场景的实证 [B19] 支持"技能作为可版本化资产"。

统一 Skill Schema：

```json
{
  "skill": "analyze-crash",
  "version": "1.2.0",
  "description": "对单个 sanitizer crash 做根因初判与去重",
  "trigger": {"state": ["TRIAGE"], "on_artifact": ["crash/*"]},
  "prerequisites": {"tools": ["debug.backtrace", "repo.symbol"], "kb": ["crash_fingerprint_index"]},
  "inputs": {"crash_artifact": "artifact_ref"},
  "context_requirements": {"budget_tokens": 60000, "needs": ["crash_report", "top_frames_source"]},
  "tools_allowed": ["repo.read", "repo.symbol", "debug.*", "kb.search"],
  "execution": {
    "type": "mini_state_machine",
    "steps": [
      {"name": "fingerprint", "action": "tool", "tool": "debug.fingerprint"},
      {"name": "dedup_check", "action": "tool", "tool": "kb.crash_lookup",
       "on_hit": {"goto": "attach_existing"}},
      {"name": "rca_loop", "action": "react_loop", "max_steps": 20,
       "prompt_pack": "prompts/skills/analyze-crash.md"},
      {"name": "attach_existing", "action": "emit", "output": "duplicate_of"}
    ]
  },
  "intermediate_state": "skills/analyze-crash/<finding_id>/state.json",
  "outputs": {"triage_record": "triage_record.schema.json"},
  "artifacts": ["backtrace", "repro_notes"],
  "failure_handling": {"on_tool_fail": "retry<=2 then mark inconclusive"},
  "validation": {"required_evidence": ["sanitizer_report"]},
  "knowledge_update": {"on_success": ["root_cause_pattern_candidate"], "on_failure": ["failure_memory"]}
}
```

首批 7 个 Skill 族（合并任务列出的 11 种角色，理由见 harness.md §4；第 6/7 族为本次增补，依据 [E15]）：

| Skill 族 | 包含技能 | 主要状态 |
|---------|---------|---------|
| recon | repo-profile、subsystem-map、history-scan（历史漏洞模式拉取）、slice（可达性工作集收敛） | RECON/UNDERSTAND |
| hypothesize | find-vulnerability-candidate、variant-from-history（[A5] 模式）、advisory-to-target | HYPOTHESIS |
| investigate | trace-call-path、taint-walk、symbol-deep-dive、apply-lens（透镜/词汇反馈） | INVESTIGATE |
| dynamic | build-project、generate-fuzz-harness（[A7][A8] 模式）、run-fuzzer、reproduce-cras输入 | VALIDATE |
| analyze | analyze-crash（上例）、analyze-patch、assess-exploitability、chain-primitives、cluster-findings | TRIAGE/CHAIN/VERIFY |
| exploit（可选，mission 开启） | exploit-recon、measure-primitive、build-payload | VERIFY（独立子 harness，见 §6） |
| closeout | verify-finding、write-report、distill-knowledge（[B20] 式蒸馏） | VERIFY/KNOWLEDGE_UPDATE |

**`variant-from-history` 按 Diffract 管线展开**（[E14]，比 AFuzz 种子模式 [A5] 多知识冷启动与技能反馈）：

```text
输入: fix commit / 修复 PR / 公开 writeup + PoC（KB ingest 自动触发）
步骤: 1. patch-diff 提取根因（结构化: 缺失校验/状态/边界 + 代码形态特征）
      2. 蒸馏为可检索模式（写 Vulnerability Memory, derived 状态）
      3. 同时蒸馏为**透镜候选**（源/汇词汇 + 检测规则，KB 透镜资产）：进入 Lens 的检测模式
        若在目标仓库命中 → 静态候选证据（candidate→suspected 的静态证据来源）
      4. 模式驱动的变体搜索（symbol/graph 检索同形态代码点 → hypothesis 批量入队）
      5. 逐变体构建 PoC（FAILURE→REVISE→RETRY，失败四分类见 §21）
      6. 双反馈：结果 → KB；"哪类模式在该社区好/坏挖" → Skill 修订提案
输出: hypothesis 队列 + KB derived 条目 + skill 修订提案（需人工 merge）
```

**新增 skill 设计要点**：

- **`slice`（recon 族，依据 [E15] M38）**：输入 entry points + commit；用 `graph.reachable` 收敛工作集（文件/函数/调用边子集）；输出 slice 对象 + 缓存键（同 entry+commit → 同 slice）。约束：slice 超预算时不拉大窗口，而做分层收敛（先模块级再函数级）。
- **`apply-lens`（investigate 族，依据 [E15] M46）**：两遍 taint 的执行者——第一遍用透镜内置的通用源/汇；Agent 识别目标特定词汇（流操作宏/读宏/分配包裹）后，把新词汇写入 Repository Memory 的 `lens` 资产并重跑。词汇产出的检测命中直接成为静态证据。
- **`cluster-findings`（analyze 族，依据 [E15]）**：triage 先把相关 finding 聚类再分类（130→36 实证）：合并同一对象跨生命周期的可疑流（引擎分报 vs triage 合流），再判 real/latent/mixed/false-positive，动态复现验证前不进主队列。
- **`chain-primitives`（analyze 族，依据 [E15] M39）**：对 ≥2 个 validated 原语建模组合（前提满足性 + 组合后的新原语 + 触发路径）；产出 `chain_record`，每步带证据引用；组合结果经人工确认后才升级为"可利用链"。
- **`exploit-*`（独立族，mission 开启，依据 [E15] M40）**：自带知识包（堆布局/glibc 结构等）与门控——每步"期望属性被测量到"才算通过（如泄露字节模式、control-flow hijack 演示），步进失败可回退；人工介入点显式建模（Quarkslab 实证中 libc base 推导与 payload 组装各需一次人工）。
- **`repair-incompatibility`（依赖升级修复，依据 [A39] 全文）**：处理"升级三方库导致的破坏性变更"（编译级）。原型=Librarian 三阶段——①错误定位（类型绑定 AST + 启发式修复顺序：父类→子类、类级→方法级→字段级）+ 双向（前向+后向）过程间数据流切片得客户端用法上下文；②检索库侧三类修复提示（签名变更 / 弃用 JavaDoc / **用法上下文变更对**，按 (库×版本×API) 精确命中，语义排序走轻量模型）；③提示装配 + 生成 + **编译反馈细化循环**：错误指纹（错误语句+前后语句白空归一，容错行号漂移）判定"原错误是否仍在"，τ_max=3；修复引入新错误时对新错误重跑并把**前次修复并入新提示**。产出修复 diff + compile evidence；**编译通过 ≠ 修复正确**，必须接功能/回归 oracle（Librarian 的幻觉修复会静默破坏语义 [A39]，双 oracle [A14]）。

Skill 修订**不自动生效**：distill 产出的是提案（diff 形式），经评测子集回归 + 人工 merge 后升版本——防止经验污染静默漂移（对应 [B18] 的 skill 生命周期治理与 [B19] 的安全审计场景实证）。

```mermaid
flowchart TD
    SM[Skill Manifest<br/>JSON · 版本化 · 注册于 Skill Registry] --> PP[Prompt Pack<br/>角色/约束/输出 schema]
    SM --> TF[Tool Facet<br/>tools_allowed 白名单]
    SM --> MSM[Mini State Machine<br/>steps + 分支 + 上限]
    MSM --> RL[受限 ReAct 循环<br/>max_steps · budget]
    RL --> OUT[Structured Output<br/>schema 校验]
    OUT --> VAL{Validation<br/>required_evidence 满足?}
    VAL -->|是| KU[Knowledge Update]
    VAL -->|否| FH[Failure Handling<br/>failure_memory]
```

## 8. Tool Architecture

```mermaid
flowchart TD
    AG[Agent Runtime] -->|tool_call request JSON| GW[Tool Mediation Gateway]
    GW --> P1[1. Schema 校验]
    P1 --> P2[2. 权限/白名单<br/>state × skill × adapter]
    P2 --> P3[3. 意图一致性<br/>decision.rationale vs params]
    P3 --> P4[4. 配额/并发/预算]
    P4 --> EX[Tool Executor]
    EX --> SBX1[Sandbox: 容器/只读挂载/网络策略]
    SBX1 --> RN[Result Normalizer<br/>统一 Observation schema]
    RN --> ART[Artifact Store<br/>大结果落盘, context 只进引用+摘要]
    RN --> AG
```

设计依据：Mediation Gateway 对应 [A33]（间接注入下的 tool-call mediation）与 [B25]（MCP 零信任授权）；结果落盘+引用对应 Scroll 的"变量绑定优于内联"[B7] 与 Anthropic 工具工程实践 [E2]。

## 9. Tool Registry

注册条目（逻辑视图；存储为 `registry/tools/*.json`）：

```json
{
  "name": "static.codeql_query",
  "version": "2.19.x",
  "transport": "local_cli | mcp",
  "description": "在已建 CodeQL 数据库上执行查询，返回 SARIF",
  "input_schema": {"$ref": "schemas/tools/codeql_query.input.json"},
  "output_schema": {"$ref": "schemas/tools/codeql_query.output.json"},
  "timeout_s": 1800,
  "retry_policy": {"max": 1, "backoff": "none", "retryable_errors": ["infra_timeout"]},
  "side_effects": ["writes:artifacts/codeql/<query_id>/"],
  "artifacts": ["sarif", "query_log"],
  "sandbox": {"network": "none", "mounts": "repo:ro,db:rw", "cpu": 4, "mem_gb": 16},
  "provides_evidence": true,
  "community_scope": ["*"]
}
```

Registry 职责：发现（按 state/skill 过滤）、版本钉定（`run_manifest` 记录实际版本）、健康检查、社区作用域（`community_scope` 为 `["openharmony"]` 的工具由 Adapter 注册）。

## 10. Tool Input / Output Schema（18 个必备工具契约摘要）

统一信封：

```json
{
  "tool_call_id": "TC-20260929-000123",
  "name": "repo.symbol_search",
  "params": {},
  "idempotency_key": "sha256:...",
  "context": {"run_id": "R-001", "state": "INVESTIGATE", "skill": "trace-call-path"}
}
→
{
  "tool_call_id": "TC-20260929-000123",
  "status": "ok | tool_error | infra_error | policy_denied | timeout",
  "summary": "给 Agent 的 ≤500 token 摘要",
  "result": {},
  "artifact_refs": ["artifact://runs/R-001/artifacts/..."],
  "evidence_ids": [],
  "metrics": {"wall_ms": 1234, "cpu_s": 0.9}
}
```

| Tool | 关键输入 | 关键输出 | 产证据? |
|------|---------|---------|--------|
| repo.search（ripgrep 封装） | pattern, path_glob, lang | 匹配列表（file:line+上下文行数） | 否 |
| repo.read | file, line_range, commit | 内容+符号锚点 | 否 |
| repo.symbol | symbol 名 / 定义 / 引用 / 调用层级 | 符号位置与调用边 | 否 |
| git.analyze | log/blame/diff/-L 范围 | 结构化历史 | 间接 |
| graph.reachable | entry point(s) + commit + depth | 可达文件/函数/调用边工作集（slices/ 记录，可缓存） | 否（派生） |
| static.taint | 源/汇词汇表 + slice 范围 | taint 路径（数据流边） | 候选证据 |
| lens.apply | lens pack（CVE/CWE 模式/词汇） | 命中列表（含合成边路径 [E15]） | 候选证据 |
| chain.analyze | ≥2 个 validated 原语 | chain_record（组合图 + 前提 + 证据引用） | 是 |
| build.run | target, config（经 Adapter 翻译为社区命令） | 二进制 artifact + 日志 + build_id | 是（build 成功事实） |
| test.run | suite/用例 | 通过/失败 + 日志 | 是 |
| static.codeql_query | query pack/自定义 QL | SARIF | 候选证据 |
| static.semgrep_scan | rules | JSON 结果 | 候选证据 |
| fuzz.run | harness_artifact, seeds, engine(afl++/libfuzzer/syzkaller), 时长/算力 | crash 列表+覆盖率 | 是 |
| sanitizer.repro | binary + input + sanitizer 选项 | 结构化 ASan/UBSan 报告 | **强证据** |
| debug.session | crash + 回溯命令集 | backtrace/寄存器/内存摘要 | 是 |
| crash.triage | sanitizer 报告 | 指纹+去重结果+初步分类 | 是 |
| patch.analyze | fix commit / PR | 根因/受影响函数/回归测试提取 | 间接 |
| kb.query | 自然语言/结构化查询 | Evidence Pack（§14） | 否 |
| evidence.store | 任意工具结果+provenance | evidence_id（不可变） | — |

## 11. Context Architecture

```mermaid
flowchart TD
    subgraph Sources
        T[Task / Mission 约束]
        RC[Repository Context<br/>Adapter 画像]
        CC[Code Context<br/>符号/调用链 JIT 检索]
        HV[Historical Vuln Context<br/>KB 模式检索]
        HY[当前 Hypothesis]
        TR[Tool Results 摘要]
        MEM[Memory<br/>Failure 优先]
        PT[Previous Trajectory 摘要]
    end
    T & RC & CC & HV & HY & TR & MEM & PT --> CBM[Context Budget Manager<br/>优先级 · token 分配 · 压缩决策]
    CBM --> AC[Agent Context<br/>拼装 + schema 约束]
    AC --> LLM[LLM]
    CBM -.compaction 事件.-> LOG[(context/compaction_events.jsonl)]
```

预算分配（默认，可在 mission.json 覆盖，总量按模型窗口 70% 计）：

| 层 | 内容 | 优先级 | 预算占比 | 生命周期 | 压缩策略 | 持久化 |
|----|------|--------|---------|---------|---------|--------|
| P0 | 任务+**Threat Model**+状态+schema 约束+预算 | 最高 | 10% | 全 run | 不压缩 | task.json |
| P1 | 当前 hypothesis + 工作代码片段 | 高 | 25% | 状态内 | 换 hypothesis 时替换 | hypotheses/ |
| P2 | 最近工具结果摘要+证据指针 | 高 | 20% | 滚动 | 旧结果→指针 | observations/ |
| P3 | Failure Memory（已证伪） | 高 | 5% | 全 run | 只增不压 | memory/ |
| P4 | 历史漏洞模式检索结果 | 中 | 15% | 状态内 | 重检索 | 不持久（KB 可查） |
| P5 | 仓库画像 | 中 | 10% | 全 run | 静态摘要 | kb 仓库画像 |
| P6 | 轨迹摘要 | 低 | 15% | 滚动 | compaction | context/ |

规则：
- **淘汰顺序** P6→P4→P5→P2(老的)→P1(换题时)；P0/P3 永不淘汰。
- **压缩 = 证据指针化**：被压内容先落盘，摘要中保留 `artifact_ref`（依据 [B4][B5] 的压缩成本实证——必须可重建）。
- **检索策略**：代码 just-in-time（[E1][C1]），稳定知识（CWE 模式、仓库画像）预取。
- **切片即上下文预算单元**（[E15]）：工作集由 `slice` 管理收束到可达闭包，Context 只装载当前 slice 的符号/调用链（P1 的代码片段来自 slice 而非全仓）；slice 切换即替换 P1 层（同"换 hypothesis 时替换"）。
- **每次装配记录** `context/context_<step>.json`（各层 token 数、来源、被裁项），供"Agent 当时看到了什么"回放（§25）。
- **成本按认知活动归因（2026-11 增量）**：编码审计显示代码定位/理解 + 漏洞推理/触发器设计占失败 run **60.4%** token，且仅 24.4% 效率方法在降本同时保效 [A40]（M56）——P1/P4 等"调查认知"层默认给足预算；压缩/检索/切片以"降本且保效"为入选门槛，而非常态默认手段。
- **供给按模型档位分档（2026-11 增量）**：CodeQL 类调用图上下文对中小模型提产 20–86%、对前沿模型仅 2% [A48]（M59）——Context 装配按 `context_tier` 模式配置（mission.json 覆盖）：中小档多吃结构化上下文（调用图/slice 锚点），前沿档少喂避免干扰。

## 12. Memory Architecture

```mermaid
flowchart TD
    subgraph RunMem[Run 级 Memory - runs/<id>/memory/]
        WM[Working: 当前 hypothesis/计划]
        FM[Failure Memory: 证伪路径]
        TM[Tool Memory: 工具结果索引]
        II[Investigation Index: 已分析对象倒排]
        CF[Crash Fingerprint Index]
    end
    subgraph KBMem[KB 级 - kb/]
        SM[Semantic: CWE/根因模式]
        VM[Vulnerability Memory: CVE→根因→补丁→回归]
        RM[Repository Memory: 子系统/构建/fuzz 入口]
        PM[Procedural: Skill 库]
    end
    RT[Agent Runtime] <--> RunMem
    RunMem -- run 结束蒸馏<br/>distill-knowledge skill --> KBMem
    KBMem -- 检索 --> RT
    RunMem -.每条带 provenance+commit.-> PV[(Provenance 记录)]
    KBMem -.每条带 provenance+commit.-> PV
```

操作语义（依据 engine.md §3.3）：写入仅在状态转移点；读取按检索而非全量（[B11]）；冲突双保留；条目字段统一：

```json
{
  "memory_id": "M-0091",
  "scope": "run | global",
  "type": "failure | tool | investigation | semantic | vulnerability | repository",
  "content": {},
  "provenance": {"source": "tool_call:TC-000123 | advisory:CVE-2025-6969", "commit": "abc123", "created_by": "skill:analyze-crash@1.2.0"},
  "valid_for": {"repo": "communication_ipc", "commit_range": ["a1b2", "c3d4"]},
  "confidence": {"source": 0.95, "extraction": 0.8},
  "status": "active | superseded | contested",
  "created_at": "2026-09-29T10:00:00+08:00"
}
```

## 13. Knowledge Base Architecture

物理五层 + 统一访问 API（KB 物理五层落地）：

```mermaid
flowchart TD
    Q["Knowledge Access API<br/>query() / ingest() / get_evidence()"] --> DS[Document Store<br/>公告/文档/issue 原文]
    Q --> VX[Vector Index<br/>语义召回]
    Q --> SG[Symbol + Code Graph<br/>tree-sitter + LSP + call graph]
    Q --> KG[Domain KG<br/>CVE-CWE-组件-补丁-TTP]
    Q --> ARF[Artifact Store 引用<br/>大对象不进 KB]
    ING[Ingest Pipelines] --> DS & VX & SG & KG
    ADV[Advisory Ingestor<br/>社区公告解析] --> ING
    GITI[Git/Commit Ingestor<br/>符号与历史索引] --> ING
    DIST[Run Distiller<br/>轨迹→模式] --> ING
    KG -.边必带 provenance.-> EV[Evidence/Provenance 层]
```

Ingest 规则：外部事实（公告/CVE）以 `raw` 进入；系统提炼为 `derived`；Agent 未验证断言为 `asserted` 且默认检索降权。NVD/公告标签不作为终审（[A23][A22]）。

## 14. Retrieval Architecture

实现 KB 检索管线，工程化要点：

```text
kb.query 输入: {"query": "...", "intent_hint": null, "repo": "...", "commit": "...",
                "budget_tokens": 4000, "exclude_status": ["asserted"]}
管线:
 1. Query Analysis → 实体识别(CVE/符号/CWE/版本)    [regex+小模型，确定性优先]
 2. Intent Classification → navigate_code | find_pattern | get_history | get_evidence | compare
 3. 并行召回: BM25 / vector / symbol / graph(1-2 跳)
 4. Metadata 过滤: repo+commit 区间+status          [前置，防噪声]
 5. Re-rank: 交叉编码器 + 结构分(调用距离/同文件聚合 [C1][C4])
 6. Sufficiency Check: 置信度低 → 返回 insufficient_context 标志 [C6]
 7. 压缩装配 → Evidence Pack
输出: {"pack_id": "EP-...", "items": [{"content": "...", "provenance": {...},
        "score": 0.87, "object_key": "func:communication_ipc!Foo::bar"}], 
        "sufficiency": "sufficient | insufficient"}
```

检索质量评测用 VulContextBench 式指标："结论依赖的代码是否被检索到"[A11]；定位能力用 VLoc-Bench 式指标 [A10]。

## 15. Artifact Architecture

```mermaid
flowchart LR
    TL[Tool Executor] -->|大结果落盘| ART[artifacts/]
    TL -->|摘要进 context| RT[Agent Runtime]
    ART -->|artifact_ref| EV[evidence/<br/>不可变条目]
    RT -->|evidence 引用| FD[findings/]
    EV --> FD
    FD -->|晋升到 confirmed| RP[report/]
    FD -->|run 结束蒸馏| KB[Knowledge Base<br/>derived/asserted 条目]
    RT -->|轨迹+决策| TRJ[decisions/ tool_calls/ observations/]
    TRJ -->|distill-knowledge| KB
    KB -->|Evidence Pack| RT
```

数据流规则：工具大结果永远先落 `artifacts/`、Agent context 只收摘要+引用（[B7]）；evidence 是对 artifact 的不可变语义封装；finding 只引用 evidence 不引用裸 artifact；KB 与 run 目录之间只经 `distill-knowledge` 单向流动（防止未验证结论回流污染）。

```text
runs/
└── <run_id>/
    ├── task.json            # 原始任务定义(用户输入的规范化)
    ├── mission.json         # Task Graph + 预算分配
    ├── run_manifest.json    # 复现五元组: task+commit+env digest+tool versions+agent config
    ├── state.json           # 状态机当前快照
    ├── state_events.jsonl   # 事件溯源日志(重放可得 state.json)
    ├── context/             # 每步装配记录 + compaction_events.jsonl
    ├── memory/              # run 级五类记忆(§12)
    ├── observations/        # 工具结果摘要序列
    ├── decisions/           # decision.jsonl(含 rationale)
    ├── tool_calls/          # 每调用一文件: request+response+metrics
    ├── slices/              # 可达性工作集记录(段契约, 可缓存复用)
    ├── skills/              # 各 skill 实例的中间状态
    ├── artifacts/           # 构建产物、fuzz 语料、SARIF、报告原文(大对象)
    ├── evidence/            # evidence 条目(不可变, 指向 artifacts)
    ├── crashes/             # crash 输入+sanitizer 报告+指纹
    ├── findings/            # finding 生命周期记录
    ├── chains/              # chain_record(原语组合: 前提+组合图+证据引用)
    ├── exploit/             # exploit 阶段产物(门控状态机+测量记录; 加密存储, §27-4)
    ├── patches/             # 生成/分析的补丁
    ├── verification/        # oracle 执行记录
    └── report/              # 最终报告(md+json)
```

**阶段输出即编排契约**（G8，[E15][D28]）：RECON 的 sliced 清单、HYPOTHESIS 的假设队列、VALIDATE 的 PoC 记录、CHAIN 的 chain_record、exploit 的测量记录，全部以结构化对象落盘且自带 provenance；任何阶段可被人工独立调用或接管（如"给一个已知 finding，从 triage 开始跑"）。

核心文件 schema 示例：

`task.json`
```json
{"task_id": "T-20260929-01", "kind": "subsystem_audit",
 "target": {"community": "openharmony", "repo_set": ["communication_ipc"], "commit": "auto:OpenHarmony-5.1.0-Release"},
 "threat_model": {
   "security_boundary": "IPC 对端进程不可信；跨进程数据均需视为攻击者控制",
   "entry_points": ["ipc_message_dispatch", "parcel_deserialize"],
   "security_goals": ["拒绝内存破坏", "拒绝越权访问", "拒绝敏感信息泄露"],
   "attacker_capabilities": ["本地低权应用", "可发送任意构造的 IPC 消息"]},
 "oversight_level": "monitored",
 "focus": {"cwe": ["CWE-190", "CWE-787"], "rationale": "IPC 反序列化历史高发"},
 "budget": {"tokens": 2000000, "wall_hours": 24, "fuzz_cpu_hours": 48},
 "created_by": "user", "created_at": "..."}
```

**`threat_model` 为必填一等字段**（Peng 2023 失败复盘的首因即"无安全边界、入口点、安全目标"[E14]）：HYPOTHESIS 状态产生的每个 hypothesis 必须声明它违反哪个 `security_goals`、经由哪个 `entry_points` 可达；无法挂靠 threat model 的 hypothesis 直接降优先级。Adapter 负责为社区提供默认 threat model 模板（如 OpenHarmony：IPC/外设输入/三方库解析面），mission 创建时可覆盖。

`hypothesis.json`
```json
{"hypothesis_id": "H-007", "state": "open",
 "claim": " deserialize 路径 length 字段无上界校验, 可导致堆溢出",
 "threat_model_refs": {"entry_point": "parcel_deserialize", "violated_goal": "拒绝内存破坏"},
 "basis": {"pattern_refs": ["KB:CWE-787-pattern:ipc-deser"], "seed": "CVE-2025-26474"},
 "falsification_plan": ["static.codeql_query:taint-ipc-length", "fuzz.run:harness-ipc-deser"],
 "created_in": {"state": "HYPOTHESIS", "decision_id": "D-0399"}}
```

`tool_call.json` / `tool_result.json`：见 §10 信封。

`observation.json`
```json
{"obs_id": "O-1042", "tool_call_id": "TC-000123", "summary": "...",
 "artifact_refs": ["artifact://..."], "evidence_ids": ["E-0056"],
 "novelty": "new | duplicate | contradiction", "consumed_tokens": 320}
```

`memory.json`：见 §12。`verification.json` / `finding.json` / `evidence.json`：见 §16/§17。

## 16. Finding Data Model

```json
{
  "finding_id": "F-001",
  "status": "candidate | suspected | validated | confirmed | rejected",
  "repository": "communication_ipc",
  "commit": "c3d4e5f6",
  "component": "ipc_core", "subsystem": "communication",
  "location": {"file": "src/ipc_serializer.cpp", "function": "ReadParcelData", "line": 412},
  "vulnerability_type": "heap-buffer-overflow", "cwe": ["CWE-787"], "cve": null,
  "hypothesis_ref": "H-007",
  "trigger": {"kind": "ipc_message", "description": "...", "poc_artifact": null},
  "root_cause": null,
  "evidence": ["E-0056"],
  "reproduction": {"status": "none", "artifact": null},
  "impact": {"confidentiality": "none|low|high", "integrity": "...", "availability": "...", "cvss_vector": null},
  "confidence": 0.72,
  "exploitability": {"status": "unassessed", "reachable_from": []},
  "primitive": {"kind": "blind-heap-write | infoleak | oob-read | ...", "chainable": false, "chain_refs": []},
  "patch": null, "regression_test": null,
  "provenance": {"created_by": "skill:find-vulnerability-candidate@1.0.0", "run_id": "R-001"},
  "history": [{"from": null, "to": "candidate", "at": "...", "by": "skill:...", "reason": "..."}]
}
```

状态晋升规则（**硬约束，由 Orchestrator 强制执行，LLM 无权直接改 status**）：

| 转移 | 条件 |
|------|------|
| → candidate | LLM 提出 + schema 合法 |
| candidate → suspected | 静态证据支持（CodeQL/Semgrep 命中同一位置）**或**第二独立路径复现该 hypothesis |
| suspected → validated | **工具级动态证据**：sanitizer 确认 / PoC 触发 / 定向 fuzz 命中（[A4][A14]） |
| validated → confirmed | 根因分析完成 + 影响评估 + （可选）补丁使 PoC 不再触发且功能测试通过（双 oracle [A14]） |
| 任意 → rejected | oracle 否定；必须写 Failure Memory |
| 记忆化检查 | 若发现与已知 CVE/历史补丁同源，标注 `duplicate_of` 而非计入新发现（PatchBench 记忆化教训 [A13]） |

`primitive` 字段在 validated 后由 `assess-exploitability`/`chain-primitives` 填充：`kind` 描述原语能力（如"攻击者可控的盲写""堆内容泄露"），`chainable` 表示是否具备与其他原语组合的可能（[E15] 的 f-007/f-005 组合实证：两个弱原语各自 validated 后才有资格进 CHAIN）。

## 17. Evidence Model

```json
{
  "evidence_id": "E-0056",
  "kind": "sanitizer_report | fuzz_crash | test_failure | poc_execution | static_query_result | build_log | advisory | commit_diff",
  "created_by": {"tool": "sanitizer.repro", "version": "clang-19.1", "tool_call_id": "TC-000123"},
  "target": {"repo": "communication_ipc", "commit": "c3d4e5f6", "file": "...", "line": 412},
  "artifact_ref": "artifact://runs/R-001/artifacts/asan/E-0056.txt",
  "environment": {"image_digest": "sha256:...", "sanitizer": "address", "arch": "arm64"},
  "summary": "heap-buffer-overflow WRITE 8 at ReadParcelData+0x1f4",
  "fingerprint": "hbo:write:ReadParcelData:ipc_serializer.cpp:412",
  "reproducible": true,
  "supports": ["F-001"], "contradicts": [],
  "immutable": true, "created_at": "..."
}
```

原则：evidence 不可变（只增不改）；finding 状态只由 evidence 组合推导；`contradicts` 支持冲突显式化（对应 [A23] 的标签不可靠问题——外部 advisory 也是 evidence 而非终审）。
**增补（2026-11 增量）——证据追踪是双向的**：前向证据（为什么判定"有漏洞"）与后向证据（为什么判定"已修复/变体已排除"）都是二等对象变一等对象：AVRI 的 Bidirectional Evidence Trace（BET，前向调查占失败 run 60.4% token [A40]，M56）、EviRepair 的证据收集/一致性验证/评审三环 [A44] 与 ExploreRepair 的多探索 agent 证据汇聚 [A43] 共同指向"修复也要完整证据链"，证据模型应允许同一 finding 携带正反方向的证据集并各自可审计。
## 18. OpenHarmony Adapter

基于对社区一手资料的检索（[E6][E7][E8][E9][D27]）：

**已核实的社区事实**：
- 代码托管：gitee.com/openharmony（官方）+ gitcode.com（manifest 默认 remote 已指向 gitcode [E9]）+ GitHub 只读镜像（815 仓 [D27]）。repo 工具 + manifest 管理，ohos.xml 含 496 个项目仓 [E9]。
- 安全公告：gitee `openharmony/security` 仓按月发布 markdown 公告，字段含 CVE/描述/影响/严重程度/CVSS 3.1/受影响版本/受影响仓库/修复 PR 链接 [E7][E8]；社区设安全问题响应工作组 [E6]。
- 构建：GN+Ninja（`hb`/`build.sh`），子系统-部件-模块三级组织（社区公开文档，Foundational 常识级）。
- 测试：XTS（xts_acts 等）、开发者测试框架 `testfwk_developer_test`、`developtools_integration_verification`（manifest 核实 [E9]）。
- **Fuzzing 缺口**：标准 manifest 中未发现一等 fuzzing 框架仓（对 ohos.xml 496 个项目名检索无 fuzz 匹配）——Adapter 需自带 fuzzing 基建（libFuzzer 经 NDK 编译 native 部件；内核面经 syzkaller 描述生成）。[本次检索事实 + 本文分析]
- **应用面（App 层）已有外部资源（2026-11 增量）**：OpenHarmony Bench 提供 153 顶层任务 / 242 F-points 的应用开发基准（DevEco Code 驱动真机验证 [A60]，M77）；HapCiD 提供 ArkTS API 兼容性检测（4,478 应用中 163 个应用含 2,040 兼容问题 [A61]，M77，准确率自报）——本 Harness 主攻系统仓面（native 部件/框架），但可复用其构建与真机验证范式，App 面评测与 ArkTS 兼容性检查可接入 §24 基准面与 §32 应用面扩展。

```mermaid
flowchart TD
    subgraph Core[Generic Core]
        TR[Tool Registry] 
        SR[Skill Registry]
        KA[Knowledge Access API]
    end
    subgraph OH[OpenHarmony Adapter]
        RD[Repo Discovery<br/>manifest 解析 · repo sync 子集]
        BD[Build Translator<br/>build.run → hb/gn/ninja 命令]
        TT[Test Translator<br/>test.run → XTS/acts]
        FZ["Fuzz Provider<br/>libFuzzer@NDK · syzkaller(内核) · harness 模板"]
        AP[Advisory Parser<br/>月度公告 md → raw KB 条目]
        CI[CI/Release 元数据<br/>Release 分支 → commit 映射]
        PROF[Repo Conventions<br/>子系统归属 · owner · 三方库标记]
    end
    OH -.注册.-> TR
    OH -.注册.-> SR
    OH -.ingest.-> KA
```

| Generic（Core 不变） | OpenHarmony Adapter 提供 |
|---|---|
| Agent/Memory/Context/Skill/状态机/Artifact/RAG/Evidence/Finding schema | repo 发现（manifest→仓清单）、构建命令翻译、XTS 测试适配、libFuzzer/syzkaller 接入、公告 md 解析器、子系统归属表、Release↔commit 映射、三方库（third_party_*）标记 |

**公告解析示例**（[E8] 实际格式 → KB raw 条目）：表格行 `CVE-2025-6969 | ability_ability_runtime 权限绕过 | DOS | 中危 | 5.0 | v5.0.3/v5.1.0 | ability_ability_runtime | PR#15369` 解析为 `{cve, component_repo, affected_versions, fix_pr_refs, severity, cvss}`，fix PR 进一步拉取 diff 进入 Vulnerability Memory 的"补丁→根因"蒸馏队列（[A35] 模式）。

## 19. Generic Community Adapter

```json
{
  "adapter": "openharmony", "version": "0.1.0",
  "repo_source": {"kind": "repo_manifest", "manifest_url": "https://gitee.com/openharmony/manifest", "include_filter": ["subsystem:communication"]},
  "build": {"detect": "build.sh | hb", "targets": {...}, "env_image": "openharmony/build-standard:latest"},
  "test": {"frameworks": ["xts", "developer_test"], "runners": {...}},
  "fuzz": {"providers": ["libfuzzer_ndk", "syzkaller"], "harness_conventions": "..."},
  "advisories": {"kind": "gitee_md_table", "url_template": ".../security-disclosure/{yyyy}/{yyyy}-{mm}.md", "parser": "adapters/openharmony/advisory_parser.py"},
  "conventions": {"subsystem_map": "...", "third_party_prefix": "third_party_"},
  "ci": {...}
}
```

新增社区（Linux：syzkaller+syzbot+cve.org 内核 CNA；Debian：sources.debian.org+security-tracker；AOSP：repo manifest+Android Security Bulletin）= 新增一个 adapter 包 + 对应 Skill 参数化，Core 零改动（G1 验收方式）。

## 20. Execution Sandbox

- 容器级隔离：构建/fuzz/调试全部在容器；默认网络 `none`（web research 工具单独走代理白名单）。
- 资源配额：cpu/mem/时长按工具声明（§9 registry `sandbox` 字段），fuzzer 支持持久模式与语料 NFS 挂载。
- 镜像内容钉定：`run_manifest.json` 记录 image digest（G3）。
- 写权限最小化：repo 默认只读挂载；补丁生成走 `patches/` 目录而非原地修改。

## 21. Build / Test / Fuzz Pipeline

```mermaid
flowchart LR
    subgraph Pipeline[漏洞调查流水线 - VALIDATE 状态内]
        H[Hypothesis] --> HG[Harness 生成<br/>LLM 搭脚手架]
        HG --> B[build.run<br/>Adapter 翻译]
        B -->|编译失败| BF[build-fix 子循环 ≤3<br/>失败配置入 Failure Memory]
        B --> F[fuzz.run<br/>AFL++/libFuzzer/syzkaller]
        F -->|crash| CT[crash.triage<br/>指纹去重]
        F -->|覆盖率停滞| HGR[Harness 再生成/换种子]
        CT --> SAN[sanitizer.repro<br/>强证据确认]
        SAN --> EV[evidence.store]
    end
```

分工原则：LLM 生成"参数化脚手架"（固定前置逻辑），fuzzer 搜具体触发值（SyzHarness 模式 [A6]）；harness 质量用 QuartetFuzz 的四原则思路做生成期校验 [A8]；多 Agent harness 生成的覆盖率反馈环参考 [A7]。

**PoC/harness 运行失败的四分类处理**（[E14] 真机验证实战归纳，写进 Failure Memory 供同类假设复用）：①缺调用顺序 → 补 setup 序列（LLM 修订脚手架）；②缺前置状态 → 补状态驱动逻辑；③数据依赖未满足 → 该参数面移交 fuzzer 搜索（SyzHarness 分工 [A6]）；④权限/环境不满足 → 切换执行上下文（如换设备镜像/服务账户）或将环境约束记入 finding.provenance。

**build-fix 子循环升级为"编译反馈修复环"**（Librarian 模式 [A39]，适用于依赖升级/三方库场景，也复用为 build-fix）：
- 错误定位顺序用启发式（父类→子类、类级→方法级→字段级）抑制级联错误；
- 修复提示 = 库侧三类提示（签名变更/弃用 JavaDoc/用法上下文变更对）经 `kb.get_fix_hint` 检索，语义排序走轻量模型；
- 提示 = 剪枝后的相关代码（只含与错误语句有数据流关系的语句，双向过程间切片）+ 错误语句 + 错误消息 + 库侧提示；生成只输出修复代码（fenced，结构化）；
- **迭代判定用错误指纹**：错误语句+前后语句白空归一拼接 → 容错行号漂移；τ_max=3；引入新错误 → 对新错误重跑并把前次修复并入新提示（增量提示，防止回归丢上下文）。

## 22. Crash Triage Pipeline

1. **指纹计算**：sanitizer 类型 + 操作(read/write) + 顶帧 N=5 归一化符号 + 触发入口 → hash。
2. **去重**：查 Crash Fingerprint Index（run 级）→ KB（跨 run 级）；命中即 `duplicate_of`，不重复 RCA。
3. **聚类（新增，依据 [E15]）**：`cluster-findings` skill 先把同一对象跨生命周期的相关 finding/cluster 合流（引擎分报 ≠ separate 漏洞），再进入分类（real / latent / mixed / false-positive）；聚类可把两个看似独立的 finding 合并成一条候选路径（如 Quarkslab 的 f-007 存储 + f-005 使用 → 同一路由令牌溢出）。
4. **根因初判**：`analyze-crash` skill（受限 ReAct，工具：backtrace/源码/符号/历史相似 crash 检索；KernelDiag 式结构化因果推理 [A9]）。
5. **产出**：triage_record（severity 初判、受影响面、是否安全相关——区分普通崩溃与安全崩溃）。
6. **失败处理**：无法复现的 crash 标记 `flaky`，降权但保留（竞态类漏洞线索）。

## 23. Verification Pipeline

```mermaid
flowchart TD
    F[Finding: suspected] --> V1{Oracle 1: 漏洞 oracle<br/>PoC/fuzz 是否触发 sanitizer}
    V1 -->|否| REJ[rejected → Failure Memory]
    V1 -->|是| V2{Oracle 2: 功能 oracle<br/>补丁后功能测试通过?}
    V2 -->|否| ITER[补丁迭代 ≤N]
    ITER --> V1
    V2 -->|是| MEM{记忆化检查<br/>与历史补丁/CVE 相似度}
    MEM -->|高相似| DUP[标注 duplicate/known]
    MEM -->|通过| CONF[confirmed]
    CONF --> REP[report + KB 蒸馏]
```

依据：双 oracle 来自 Vul4Py [A14]；记忆化检查来自 PatchBench [A13]；"必须工具级确认"来自 FuzzingBrain V2 [A4] 与作弊实证 [A32]；验证作为独立架构层参考 [B22]。

**补充：生产配置一致性门（依据 [E15] M42）**：PoC/复现验证必须在与真实部署一致的构建配置下进行——FreeRDP 的路由令牌溢出仅在 `WITH_VERBOSE_WINPR_ASSERT=OFF`（Debian/Ubuntu 构建）下触发，断言开启的构建会提前 abort、造成"验证通过"的假象。因此：①run_manifest 必须记录构建 flags/配置（G3 五元组的 env digest 中显式包含）；②验证任务声明 `production_config`（Adapter 提供社区默认配置，如发行版 flags）；③同一 PoC 至少同时在"候选配置"与"生产配置"下验证，配置差异导致的路径差异记入 failure/验证记录。这与 §21 的"权限/环境不满足"四分类处理呼应——**验证的是哪个二进制，比验证是否通过更重要**。

**修复场景的 oracle 分层（编译 → 语义，依据 [A39] + [A14]）**：修复循环里**编译反馈是廉价中间 oracle**（定位错误、判定"原错误是否仍在"），但**编译通过 ≠ 修复正确**——Librarian 失败分析中的"幻觉修复"能过编译却静默破坏语义（如改错返回类型后未同步调用点）。因此修复产物在过编译后必须再跑：①现有测试/回归（functional oracle [A14]）；②对修复前可复现的缺陷，重跑其触发/复现（漏洞 oracle）；③修复 diff 的记忆化/历史相似度检查（[A13]）。两类 oracle 分离成管道（compile → semantic），各自记录为独立 evidence。

**对抗回归门（2026-11 增量）**：补丁阻断原 PoV ≠ 漏洞根因已移除——P2Patch 在 101 个 C/C++/Java CVE 上实测 **41% 的对抗 run 在补丁已阻断原 PoV 后仍发现变体 exploit** [A41]（M57）。因此"确认"不应止于"修复后原 PoC 不再触发"，须追加**对抗回归**：用 exploitation 视角对已修补目标重跑变体路径（variant re-attempt），对抗回归通过才计为修复完成；该门是所有修复类 Skill（repair-*、dependency-upgrade）的公共出口（对应 harness.md §6.10-2 与 §8-17，engine.md §5.2 分类账）。

## 24. Evaluation Framework

三级指标（任务 §17 全覆盖）：

**Agent 层**：Task Success、Tool Success Rate、调查深度（状态到达分布）、效率（证据/token、证据/小时 [A31]）、Loop Rate（重复调用比 [B21]）、Failure Recovery Rate、压缩质量（重获取成本 [B4]）、检索充分性（结论依赖代码命中率，VulContextBench 式 [A11]）、定位准确率（VLoc-Bench 式 [A10]）。

**漏洞发现层**：Precision = confirmed/(confirmed+rejected)、Recall（对植入/已知漏洞集）、FP/FN、Unique Findings（指纹去重后）、Validated Findings、记忆化率 [A13]。

**成本经济性**（token 经济学时代的核心产能指标 [E14][A31]）：`cost_per_confirmed_finding`（总成本/确认漏洞数）、`iterations_per_poc`（PoC 收敛平均迭代数，[E14] 自报约 2 次可作参照点而非目标）、`tokens_per_validated_finding`、`fuzz_cpu_hours_per_unique_crash`。所有基准报告必须附成本列（[A31]）。

**注意力/漏斗指标（新增，依据 [E15] G7）**：`findings→clusters→real&reachable` 漏斗各层规模与收敛比（Quarkslab 单次 130→36→20 仅作参照点，见 sources.md 不确定性 7）；`slice_hit_rate`（相关 slice 是否进入 top-k，Quarkslab 实证机械排名会把相关切片排到 166/109——**排名只排序不裁决**，M43）；`chain_success_rate`（validated 原语 → 可用链）；`exploit_gate_pass_rate`（每道 exploit 门测量到期望属性的比例）。这些指标回答"系统为研究者节省了多少注意力"，与 Precision 互补。

**修复域指标（新增，依据 [A39] 全文）**：`fix_up`（一次升级内全部错误修复的比例）与 `fix_er`（单个错误修复比例）两级；`fix_refine_iters`（平均修复迭代次数，Librarian τ_max=3 为参照）；`fix_hint_coverage`（多少错误可检索到 ≥1 类库侧提示，Librarian 基准 91.4%）；`manual_fix_time_reduction`（人工修复耗时降幅，Librarian 自报 61–83% 作参照）。修复产物须过"编译 → 语义"两级 oracle 后方计为"已修复"（§23）。

**工程层**：Reproducibility（重放一致率）、Resume Success Rate（kill 后无损恢复率，对齐 [B10] 六性质）、Tool Reliability（各工具错误率/超时率）、Retrieval Quality（§14 指标）、**Harness 组件可靠性（2026-11 增量）**（组件×任务×run 可靠性矩阵，TraceTrial-Bench 式 [B34]，M67——与 B1 的 harness 效应、A48 的供给分档互证：组件本身是待测对象）。

**Benchmark 设计**：以 ARVO（可复现漏洞 atlas [A24]）+ AIxCC 决赛数据集（FuzzingBrain leaderboard [A3][A4]）+ OpenHarmony 历史公告回溯集（用 [E7] 的月度公告构造"当时是否可发现"回测）三层构成；所有结论同时报告成本 [A31]；基准完整性防护参考 BenchShield 思路（instrumentation 保证奖励/结论不可伪造）。修复域补充第三层：Librarian 基准（278 升级/2,871 错误/166 库，[A39]）+ CompSuite [A36] + REQBench [A37]，用于校验依赖升级修复技能。
**基准真实性防护（2026-11 增量）**：LLM 修补基准本身存在 agent/framework/dataset 三级失真，developer-test 通过率低且不随模型提升（"抑制症状而非治愈根因"）[A46]（M60）；训练数据溯源在现实后训练设定仍近随机（最好方法 AUC 0.529）[A59]，受控暴露 collection 级才可达 80% power [A58]——基准条目需以 provenance 记录（数据何时入选、是否进入训练集候选），修复结论以"对抗回归+功能回归"为门，不以 developer-test 通过率为准（M60，见 evidence-matrix §7 表）。

## 25. Observability

八类 Trace（全部 JSONL，可 replay）：

| Trace | 内容 | 回答的问题 |
|-------|------|-----------|
| Run Trace | 状态转移事件流 | run 走到哪、为何停留 |
| Agent Trace | decision.jsonl（含 rationale） | 为什么做这个决定 |
| Tool Trace | 请求/响应/指标/mediation 裁决 | 为什么调用该工具、参数从哪来 |
| Context Trace | 每步装配记录+被裁项 | Agent 当时看到了什么 |
| Memory Trace | 记忆读写与命中 | 结论受了哪些记忆影响 |
| Retrieval Trace | 各通道召回+重排分+过滤原因 | 证据从哪来、漏了什么 |
| Decision Trace | finding 状态转移+依据 evidence | 为何从 candidate 晋升 validated |
| Finding Trace | finding 全生命周期 diff | 结论演化史 |

回放器：`avr replay <run_id> --at D-0399` 重建任意决策点的完整 context（context trace + artifact 引用）。依据 [A34]（evidence tracing 综述）、[A30]（CTF 轨迹 provenance）。
**增补（2026-11 增量）**：① Agent 是 *ephemeral insider threat*——推理/决策/工具调用随会话消失，观测必须在会话消失前固化成本结构（Agent Trace / Tool Trace 是 agentic provenance 的工程形态）[B36]（M79）；② 评测/审计用的行为检测器"静默改写工具输出"是标签与真相分歧的关键失效模式，评测标签本身是测量产物 [B35]（M78）——回放器与检测器标签分离存储，结论不以检测器标签为终审。

## 26. Failure Recovery

汇总表见 engine.md §5.2；架构落点：
- LLM 失败：Runtime 内重试 + 模型降级链；**不产生新状态事件**（重试透明）。
- Tool 失败：registry `retry_policy`；连续失败 → 该工具对此目标熔断，写 Tool Memory。
- 状态级失败：回退到前一 checkpoint（事件溯源保证一致 [B10]；回滚对齐 context 与环境 [B9]）。
- Mission 级失败：预算/死循环/连续状态失败 → 优雅终止于 KNOWLEDGE_UPDATE（失败经验也是知识）。
- 恢复正确性验收：Resume 后重复副作用数必须为 0（effect exactly-once [B10]）。

## 27. Security Boundaries

1. **间接注入防护**：所有外部内容（issue/公告/代码注释）视为不可信数据；Mediation Gateway 校验 tool call 与任务意图一致性 [A33]；高权限工具（写、网络、执行）需 policy 放行 [B25]。
   - **真实世界佐证**：Peng 报告在 DFIR 实战中发现攻击者在遗留物中埋入 "pentest"/"red team"/"security audit" 等关键词以欺骗防守方的 AI 分析（含 200 万美元以上加密资产盗窃的 APT 事件）[E14]——**攻击者已开始针对 AI 分析链做对抗**，知识摄取侧同样需要对公告/writeup/PoC 文本做注入扫描（入 KB 前过一道注入检测，命中即隔离为 quarantine 状态）。
2. **权限分层**：子 Agent 仅获其 skill `tools_allowed` 白名单；fuzz worker 无 KB 写权限。
3. **供应链自防护**：三方工具版本钉定+哈希；adapter 的社区源（gitee/gitcode）内容进 KB 前标记来源可信级。
4. **产物安全**：PoC/exploit 产物加密存储、访问审计；不对外发布未协调披露的 0day 细节（对接社区响应流程，如 OpenHarmony 安全问题响应工作组 [E6]）。
5. **高价值阶段附加门控**：CHAIN 与 exploit 产物（`chains/`、`exploit/`，§15）默认加密且不进常规 KB 检索（可利用细节不进入会被其他任务检索的知识面）；chain_record 中"组合可行"结论须经人工确认后才升级（§6 CHAIN / §7 chain-primitives）。
6. **透镜词汇的注入面**：`lens` 词汇/规则来自补丁蒸馏与历史数据（含 writeup/PoC 文本），与公告/writeup 同源——入 lens 前同样过注入检测（§27-1 的 quarantine 语义扩展至规则/词汇资产）。
7. **记忆持久化的注入面（2026-11 增量）**：长期记忆（含 personal memories/projects/skills/MCP 向量）是**跨会话注入**的载体——注入内容写入后可在无攻击者的新会话继续生效，三个前沿模型的全部 NIST 目标均可达成 [B26]；MemHarmBench 以"先注入、再移除攻击内容、新会话合法任务复测"建模受害者中心威胁 [B27]（M61）。写入口做来源/授权校验，读入口做隔离，KB 摄取前过注入扫描（扩展 §27-1 的 quarantine）。
8. **约束执行确定性化（2026-11 增量）**：流程约束（状态机转移/阶段放行）编译为**确定性符号门**（StateGate：state file + validator + orchestrator，语义约束与文本载体解耦 [B33]，M62）；技能外发副作用（写/网络/支付类动作）以**确定性运行时门**按接收方/对象/金额等维度校验、由确定性解码器执行不依赖 LLM 判定（RuntimeTickets [B31]，M63）；恶意技能在摄取前经程序分析扫描（跨自然语言+代码统一 IR 的 xPDG 与属性传播，ClawHub 66,157 技能检出 627 恶意 [B32]，M63）。这三者把 §27-1 的 tool-call mediation 从"Gateway 意图校验"进一步下沉为**可验证的确定性门 + 运行时门**。[B38] 的 MCP 日志后置注入（ASR 62.64–100%、三防御残留 >55%）与 GatewayBench [B39] 表明网关是必需件而非可选件（M64，见 evidence-matrix §7 表）。
## 28. Scalability

- **水平扩展**：状态机单 run 单 Orchestrator 实例；fuzz/build 等重负载走任务队列（worker 池，幂等 key 防重 [B10]）；多 mission 并行共享 KB 读、队列化写。
- **成本扩展**：LLM 调用分级（路由：分类/抽取用小模型，根因/补丁用大模型；prompt routing）；fuzz 算力与 LLM 预算在 Scheduler 统一仲裁 [A1][A31]。
- **数据扩展**：KB 各索引独立伸缩；代码图按仓分片（切片缓存随图分片）；Artifact Store 冷热分层。
- **确定性层扩展**：graph.reachable/lens 计算是 CPU 密集但**确定可缓存**的——切片按 (entry, commit) 缓存复用；lens 命中与 taint 路径在 worker 池并行（与 fuzz worker 同队列，幂等 key [B10]），不吃 LLM 预算 [E15]。

## 29. Multi-Agent Strategy

采用"**Orchestrator + 状态内主 Agent + 按需 sub-agent**"（依据 harness.md §3.3/§4）：
- 派生条件（满足其一）：预计 token 消耗 > 阈值的重分析（如全仓 call graph 构建判读）；需干净 context 的独立判断（补丁评审）；并行假设验证。
- 返回契约：sub-agent 只回传结构化结论 + evidence 引用 + token 消耗（Anthropic 蒸馏回传实践 [E1]）。
- 不做：自由多 Agent 群聊式协作（漂移与作弊风险 [A32][A28]）；角色人设分工（无证据收益）。
- exploit 阶段（§6）：sub-agent 只承接**有界子任务**（解读泄露字节、枚举写可达对象、验证堆布局假设、为单个实验生成 harness [E15]），步进门控由独立 harness 而非自由迭代决定；人工在门控点介入（Quarkslab 实证 2 次干预）。

## 30. Deployment Architecture

```text
单机 MVP: docker compose(orchestrator, runtime, kb(postgres+向量+图), sandbox runtime)
团队级:   + 任务队列 + fuzz worker 池 + 对象存储(artifacts) + KB 服务化
对接:     CI webhook(新 commit → 增量 mission)、公告订阅(新月度公告 → variant-from-history 任务)
```
所有组件以本地可部署为先（OSS-CRS 教训：基建绑定即死亡 [A1]）；LLM 供应商可插拔（buttercup 多供应商实践 [E10]）；memory/knowledge 以模型无关的结构化形式存储以耐受模型升级（memory portability [B15]）。

**编排层参考实现**：mission.json/Task Graph 的声明式语法以 Seclab Taskflow Agent [D28] 为参考（taskflow-as-code，原则 12）——任务节点含 `must_complete`/条件边/类型化输出/任务级 checkpoint，语义对齐而无须照抄其代码；CLI 提供 `--lint`（任务图静态校验，[D28] 的 lint 能力）。部署形态上，阶段间结构化契约（§15）可直接支撑"人工用 CLI 从任意阶段进入"（G8）。

## 31. MVP Architecture（8 周可交付）

范围裁剪：单社区（OpenHarmony）、单语言面（C/C++ native 子系统）、单 fuzzer（libFuzzer 经 NDK）、单机部署。

必须有的最小集：
1. Mission/State Machine/事件溯源（INIT→RECON→UNDERSTAND→HYPOTHESIS→INVESTIGATE→VALIDATE→TRIAGE→VERIFY→KNOWLEDGE_UPDATE→DONE，全量 10 状态 + CHAIN（mission 开启）；**状态机不裁**，裁的是各状态内的技能深度）。
2. Tool 最小集：repo.search / repo.read / repo.symbol(tree-sitter) / git.analyze / **graph.reachable**（可达性切片） / **static.codeql_query**（确定性候选透镜） / build.run / fuzz.run / sanitizer.repro / crash.triage / kb.query / evidence.store（12 个）。
3. Skill 最小集：repo-profile、**slice**、find-vulnerability-candidate、generate-fuzz-harness、analyze-crash、**cluster-findings**、verify-finding、distill-knowledge（8 个）。
4. KB 最小集：Document Store（公告）+ Symbol Index + Finding/Evidence 表；向量与 KG 延后。
5. Lens 最小集：OpenHarmony 历史公告 → 补丁 → CWE 模式的种子 lens（含 IPC/反序列化面与 CWE-190/787 模式，demo 期先手写 3–5 条对标历史漏洞）。
6. OpenHarmony Adapter 最小集：manifest 子集同步、build 翻译、公告解析。
7. Observability 最小集：decision/tool/finding 三类 trace + replay。

MVP 验收：对 OpenHarmony 某历史公告版本区间做回溯回测，系统能在不被告知 CVE 的情况下，对 ≥1 个历史漏洞产出 validated finding 且证据链完整（含确定性候选证据 + 动态复现），并输出切片清单与漏斗记录（findings→clusters→real&reachable）。

## 32. Future Architecture

- Linux Adapter（syzkaller+syzbot+KernelCTF 数据，SyzHarness 式补丁复现 [A6]）→ Debian/AOSP 复用框架。
- 种子调度的学习化（AFuzz DPP-MAP → 按历史产出学习排序 [A5]）。
- 技能自演化（trace→skill 蒸馏自动化 [B20]；Skills 生命周期治理 [B18]）。
- 跨社区漏洞模式迁移（同根因跨实现变体 [A5]）。
- 漏洞可利用性深度评估（VEX-Bench 方向 [A12]）与内核 exploit 生成评测对齐 [A29]——谨慎， gated 发布。
- **Deterministic Core 全量落地**（[E15]）：自建全仓代码图（含函数指针合成边）+ 静态污点引擎（两遍：通用 + 目标词汇）+ Lens 资产库（补丁蒸馏持续补充），与 Agent 层形成"确定性过产 → Agent 吸收"闭环；切片缓存与透镜并行化（§28）。
- **CHAIN / Exploit 深化**：链式利用的自动组合搜索 + 半自动 exploit grader（属性测量自动化），人工保留在门控点（Quarkslab 干预点迁移为可配置人工策略 [E15]）。
- **库升级修复（Dependency Upgrade Repair）**：复用 Librarian 机制（[A39]，见 §7 `repair-incompatibility`）保障三方库安全升级——OpenHarmony 的 `third_party_*` 升级、CVE 修复版本跟进时可自动修复破坏性变更；配套 fix_hint 资产与跨语言适配（先 Java/C 面，再随 Adapter 扩展）。这是把"上游漏洞→升级→回归"闭环做成自动化的关键能力（[A39][A37][A38]）。

## 33. Trade-offs

| 决策 | 所得 | 所失 | 依据 |
|------|------|------|------|
| 状态机优先于自由 Agent | 可恢复/可审计/防漂移 | 实现复杂度; 突发路径灵活性 | [A28][B10][B24] |
| 证据硬闸门 | 低误报、可问责 | 吞吐下降; "看起来慢" | [A4][A13][A14][A32] |
| 事件溯源 | resume 正确性 | 存储与重放成本 | [B10] |
| Adapter 抽象 | 跨社区迁移 | 初期比直连社区 API 慢 | [A1] |
| 混合检索而非纯 GraphRAG | 代码精度+成本可控 | 索引维护面大 | [C3][C7][C1] vs [D6][D7] |
| Mediation Gateway | 注入防护 | 每调用延迟+策略维护 | [A33][B25] |
| 记忆模型无关化 | 模型可升级 | 丢失部分模型特化优化 | [B15] |
| 确定性核心承担候选生成 | 成本可控、可复现、召回宽 | 需要图/污点/透镜工程投入 | [E15] |
| 阶段间人机协同（G8） | 研究者在任意阶段介入/接管 | 人工注意力仍占一部分时间 | [E15][E14] |
| CHAIN/Exploit 独立门控 | 高价值结论可问责、可测量 | mission 开启面扩大、周期拉长 | [E15] |
| Taskflow-as-Code 编排 | 任务图可版本化/lint/复用 | YAML 语法学习与迁移成本 | [D28] |
| 编译反馈作中间 oracle + 语义 oracle 收尾 | 修复与调查共用廉价反馈，防幻觉修复 | 每修复产物多跑一轮语义验证 | [A39][A14] |
| fix_hint 资产（库侧提示缓存） | 跨项目复用、降提取成本 558s→缓存 | 需维护 库×版本×API 索引 | [A39] |

## 34. Implementation Roadmap

| 阶段 | 周期 | 内容 | 出口标准 |
|------|------|------|---------|
| P0 地基 | W1-2 | runs/ 目录规范、事件溯源状态机、Tool 信封+Registry、evidence.store | kill-resume 一致性测试过（[B10] 六性质自测） |
| P1 最小闭环 | W3-4 | Runtime ReAct、12 个 MVP 工具（含 graph.reachable/static.codeql_query）、build.run+fuzz.run 沙箱、OpenHarmony Adapter(同步+构建) | 对单一仓完成 build→fuzz→crash 落盘；可达性切片可产出 |
| P2 分析闭环 | W5-6 | 8 个 MVP Skill（含 slice/cluster-findings）、Context Budget Manager、Finding 状态机+双 oracle 验证、analyze-crash、种子 Lens | 历史 crash 复现并 triage；lens 命中历史漏洞 |
| P3 知识闭环 | W7-8 | 公告解析 ingest、Investigation/Failure Memory、distill-knowledge、生产配置一致性门、漏斗指标、三类 trace+replay、回测基准 | MVP 验收（§31） |
| P4 加固 | W9-12 | Mediation Gateway 策略、评测 harness（检索充分性/定位/成本/漏斗）、sub-agent 派生、KB 向量+KG、CHAIN 试点 | 回测集指标报告；≥1 条 chain_record |
| P5 迁移验证 | W13+ | Linux Adapter 试点（验证 G1）、多 mission 调度、Exploit 门控试点 | 第二社区跑通同生命周期 |

---

## 附：文档间引用关系

- 调研依据：`harness.md`（系统形态）、`engine.md`（Agent 工程）、architecture 内部 KB 设计（知识库）
- 全部来源：`sources.md`；关键论断的证据映射：`evidence-matrix.md`
