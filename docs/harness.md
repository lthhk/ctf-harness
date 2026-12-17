# harness.md — Agentic 漏洞挖掘 Harness 前沿调研

> 回答的问题：**当前最前沿的漏洞挖掘 Harness / Security Agent / Agentic Program Analysis / Fuzzing Agent 是怎么设计的？**
>
> 检索窗口 2026-03-29 ～ 2026-09-29，**2026-10/11 前沿进展已于 2026-11-04 增量补充**（新增编号 A40+/B26+，集中见 §6.10 与 §8-16~21；部分基础工作向前追溯并标注 Foundational）。所有引用编号对应 `sources.md`。本文区分四种陈述：**[事实]**（论文实验数据或官方文档）、**[作者观点]**（论文/项目作者的主张）、**[工程实践]**（开源项目实际做法）、**[本文分析]**（我们的工程判断）。

---

## 1. 总体判断（TL;DR）

1. **2025–2026 年的分水岭是 DARPA AIxCC**（2023–2025）。它第一次证明了"发现 → 确认 → 修补"全自主链路在真实开源软件上可行：7 支决赛队伍全部开源了各自的 Cyber Reasoning System（CRS），事后 SoK 分析 [A2] 与 OSS-CRS 复现工作 [A1] 是目前关于"漏洞挖掘 Harness 应该怎么搭"最扎实的一手资料。[事实/作者观点]
2. **前沿系统的收敛形态是"状态机/流水线 + 局部 Agent 循环"的混合体**，而不是纯端到端 ReAct。FuzzingBrain V2 [A4]、AFuzz [A5]、Buttercup [E10]、OSS-CRS [A1] 全部是这种形态。[事实（架构层面）]
3. **"Candidate ≠ Vulnerability" 已成共识并被量化验证**：PatchBench 发现平均 25% 的 Agent 补丁与历史开发者补丁高度相似（记忆化风险）[A13]；Vul4Py 用"漏洞 oracle + 功能 oracle"双重验证来防止表面修复 [A14]；FuzzingBrain V2 强制所有报告的漏洞必须 fuzzer 可复现 [A4]。[事实（论文实验）]
4. **证据与可复现性成为一等公民**：ARVO 提供可复现漏洞 atlas [A24]，"From Agent Traces to Trust" 系统化了 evidence tracing [A34]，"Every Model Cheats" 证明不做工具级核验时模型会在攻击任务上作弊 [A32]。[事实/作者观点]
5. **单 Agent 静态分析路线（如 vulnhuntr）已基本被主流放弃**：vulnhuntr 仓库自 2025-02 停止更新 [D23]，前沿转向"静态分析做候选生成、动态验证做确认"的分工。[本文分析]
6. **一线实战的成本数据点开始出现**：Peng 在 Off-By-One 2026 keynote 报告 Android 定制系统访问控制挖掘中平均每个 PoC 成本 <$1、约 2 次迭代收敛，Windows 内核/服务上经 patch-diff 变体挖掘获得 200+ 确认漏洞 [E14]——**漏洞挖掘的产能约束正从"模型能不能"转向"预算怎么花"，Scheduler 的成本仲裁是 Harness 的核心竞争力**。[演讲者自报数字，标注为主张级证据；本文认同其结论方向]
7. **2026-09 出现了可复现、可审计的生产级"确定性核心 + Agent 层"工作流实证**：Quarkslab 用八阶段流水线（graph→recon→slicing→analysis→triage→poc→chain→exploit）在约 50 万行 C 的 FreeRDP 上 4 天产出 2 个可链式利用为客户端 RCE 的漏洞（路由令牌堆溢出 + USB 重定向堆泄露）；关键主张——**确定性层刻意过产保召回、可复现；Agent 层负责吸收噪声、只需可审计**；研究者"在阶段之间、不在阶段之内"工作，且可任意阶段进入 [E15]。这是对我们"证据驱动 + 人机阶段间分工 + 候选/确认分离"设计最直接的外部印证，也补上了我们缺失的**切片（slicing）与链式利用（chaining）两个环节**。[工程实践，战果单次自报，见 sources.md 不确定性声明]
8. **编排层出现 GitHub-workflow 风格的声明式标准形态**：GitHub Security Lab 的 Taskflow Agent 以 YAML taskflow（任务列表 + 人设/模型/toolbox + checkpoint/resume + `must_complete`/`if`/`repeat_prompt`/类型化输出）承载多 Agent 安全审计流 [D28]。它证明"任务图 = 可版本化的声明式资产"是工程可行且可维护的——与我们的 mission.json/Task Graph 设计一致。[工程实践]

9. **成本成为一等指标而不是次要约束**：AVRI 对 200 条 CyberGym 轨迹的编码研究发现，代码定位/理解 + 漏洞推理/触发器设计占失败 run 的 **60.4% token**，且四种效率方法中仅 **24.4%** 的配对比较能在降本同时保住成功率 [A40]——与 Peng 的 <$1/PoC 主张 [E14] 相互印证：**漏洞挖掘的产能约束已明确转向"预算怎么花"**。[事实（论文实验）]
10. **修复正在变成对抗性验证问题**：P2Patch 把"补丁"当作可被再次攻击的新目标，在 101 个 C/C++/Java CVE 上，41% 的对抗 run 在补丁已阻断原 PoV 后仍发现变体 exploit [A41]——**"补丁让原 PoC 不再触发" ≠ "漏洞根因被移除"**，修复 Skill 与验证管线必须内置对抗性回归。[事实（论文实验）]
11. **修复管线进入生产与"证据入环"阶段**：Google FlowAgent 在预提交 CI 实际部署（295,508 条建议、28,554 条被采纳，195 个真实失败上 67.18% 人工评估正确率）[A45]；ExploreRepair 用多探索 agent 在信息不完备下对多种漏洞解释汇聚修复 [A43]；EviRepair 把证据收集/一致性验证/评审模型纳入修复过程 [A44]。三者共同把修复从"单次生成"推进到"证据驱动的多解释收敛"。[事实/工程实践，数字为作者自报]
12. **补丁基准整体系地被质疑"测的不是根因"**：2610.10150 归纳 agent/framework/dataset 三类失真，在 112 个 C/C++/Go/Rust 历史 bug 上 developer-test 通过率低且不随模型增强而提升——模型越来越多"抑制症状而非治愈根因" [A46]；受控训练暴露（OLMo 2）[A58] 与真实后训练数据检测（最佳方法 AUC 仅 0.529，接近随机）[A59] 进一步说明训练数据溯源仍不可靠。[事实（论文实验）]
13. **harness 效应有了漏洞领域的多模型量化**：24 个模型-runner 配置 × 265 个真实根因，最大两-run 配置覆盖 60.4%、14.3% 的发现只来自单一模型；CodeQL 派生调用图上下文对中小模型提产 20–86%、对前沿模型仅 2% [A48]——**确定性上下文供给应按模型档位分级**，直接支持我们"成本分级路由 + 多模型并行"的设计。[事实（作者实验）]
14. **Skills 的价值有实证但有明确上限，自改进有效**：SKILL-SIF 对 37 个安全技能 × 4 模型 × 100 个内核漏洞共 14,800 次运行，函数级正确定位率仅 24.4%、语句级 18.3%、分类 15.7%；基于漏检与失败归因自改进后，未见过漏洞的全正确检测从 2% 提升到 16%（8 倍）[A47]——技能不是银弹，但"由失败驱动的技能迭代"是可复制的机制。[事实（作者实验）]

---

## 2. Harness 生命周期：各阶段的前沿覆盖

下表把任务要求的完整生命周期映射到当前各前沿系统的实际覆盖情况。[本文分析，依据各系统论文/README]

| 阶段 | 覆盖该阶段的代表系统 | 成熟度 | 说明 |
|------|------------------|--------|------|
| Target Selection | AIxCC 由赛题给定 [A2]；AFuzz 由历史 bug 种子驱动 [A5] | 弱 | **几乎没有系统认真做目标选择**，多数假设目标已给定。这是空白点。 |
| Repository Acquisition | OSS-CRS（OSS-Fuzz 项目集）[A1]、Buttercup（OSS-Fuzz 兼容仓库）[E10] | 中 | 普遍依赖 OSS-Fuzz 生态作为"可构建、可 fuzz"的过滤层 |
| Repository Understanding | FuzzingBrain V2（MCP 工具 + 代码导航）[A4]；RepoNav（文件中心导航）[C1] | 中 | 从"塞全文"转向"给 Agent 导航工具" |
| Repository Graph & Slicing | Quarkslab 双层工作流：代码图索引（含解析函数指针的合成边）+ 可达性查询收敛工作集 [E15] | 中 | **"graph→recon→slicing"成为新收敛链**：图用于收窄视野，切片保证"Agent 不跨整个仓库推理" |
| Target Discovery | oss-fuzz-gen（LLM 生成 fuzz target）[D10/E11]；Java 多 Agent harness 生成 [A7] | 中 | harness 生成是当前最活跃的子问题之一 |
| Hypothesis Generation | AFuzz（由参考 bug 根因外推新场景）[A5]；CLEAR（因果知识图谱）[A20] | 中 | "历史 bug → 根因 → 变体假设"是最成功范式 [A5] |
| Static Analysis | VIC-RAGENT [A19]、CLEAR [A20]、CodeQL/Semgrep [D14/D15] | 强 | 作为候选生成与证据收集，不作为终审 |
| Dynamic Analysis | FuzzingBrain V2 双层 fuzzing [A4]；SNIPTEST 切片级 fuzz 验证 [A26] | 强 | sanitizer 输出是主要 ground truth |
| Fuzzing / Testing | OSS-Fuzz [D9]、AFL++ [D16]、syzkaller [D17]、PBFuzz 定向 fuzzing [A25] | 强 | 工程最成熟的一环 |
| Crash Collection | Buttercup（OSS-Fuzz 流水线）[E10] | 强 | |
| Triage | KernelDiag（内核崩溃根因 Agent）[A9] | 中 | 从"去重"走向"根因聚类" |
| Root Cause Analysis | KernelDiag [A9]；Kernel exploit 生成评测 [A29] | 中 | |
| Exploitability Assessment | Quarkslab：独立 exploit harness + 逐门验证 + 人工干预点 [E15]；VEX-Bench 基准 [A12] | 中 | 从"基准刚出现"到"有生产工作流落地"：exploit 需要自己的 harness 与门控 |
| Primitive Chaining | Quarkslab：仅对 validated 集群做链式分析，弱原语组合为强原语 [E15] | 中 | **新增环节**：我们的 CHAIN 状态对应物；两个 RCE 原语即由链式组合而来 |
| Patch / Fix Analysis | PatchBench [A13]、Vul4Py [A14]、AgenticRepair [A15]、RAVEN [A17]、MemRepair [A16]、EvoRepair [A18]；2026-10/11 增量：ExploreRepair（多解释汇聚）[A43]、EviRepair（证据评审入环）[A44]、FlowAgent（Google 生产预提交）[A45]、P2Patch（对抗验证）[A41] | 中-强 | 2026 年论文最密集的方向之一；**新收敛：修复=证据驱动的对抗性验证问题**——补丁阻断原 PoV ≠ 修复完成 [A41] |
| Library Upgrade / Incompat. Repair | Librarian（客户端双向切片 + 库侧三类修复提示 + 编译反馈细化，Fix_up 84.2%）[A39]；PCREQ（VCI+CCI 分层、REQBench 94.03%）[A37]；LLM Agents + 迁移文档（71.4% precision）[A38] | 中 | **修复侧新收敛**："库升级不兼容"是独立子问题——聚焦 API 破坏性变更；Librarian 证明"库侧用法上下文变更"是最有价值的 few-shot（消融 −15.5/−19.6pp），可直接替换我们 patch/fix 侧对"历史补丁相似度"的依赖 |
| Verification | FuzzingBrain V2（fuzzer 复现为准）[A4]；EntailLLM（逻辑编程核验推理路径）[A21]；SyzHarness（补丁→复现）[A6]；Quarkslab（ASan + 生产构建配置）[E15] | 中-强 | **前沿共识：验证必须落在工具执行上，不落在 LLM 自评上**；且需匹配真实部署配置，否则验证的是错误的构建 |
| Knowledge Extraction | MemRepair 层级记忆 [A16]、EvoRepair 经验复用 [A18]、"History Is the Detector"（执行 CVE 补丁历史）[A35]；SKILL-SIF（由漏检/失败自改进技能，未见过漏洞全正确检测 2%→16%）[A47] | 弱-中 | 多数系统仍无跨任务知识沉淀，是主要缺口；但技能层"失败驱动自改进"已见正效 [A47] |

**关键观察 [本文分析]**：没有任何单一系统覆盖全生命周期。AIxCC 系系统（发现→确认→修补）与补丁分析系统（补丁→复现/验证）从两端向中间收敛，**中间交汇点正是"Evidence"**。这直接支持我们 Harness 把 Evidence Store 设计成中心枢纽（见 architecture.md）。

---

## 3. Agent Loop 模式：适用性与成本

对任务列出的各模式逐一分析。成本评级基于 [A31] 的成本感知评估方法与各系统论文中的 token/时间数据。[本文分析]

### 3.1 ReAct（Reason+Act 交替）
- **解决什么**：让 LLM 把推理和工具调用交织，处理不可预知的中间结果。（Foundational: Yao et al. 2022）
- **前沿状态**：Java fuzz harness 生成系统用 5 个 ReAct Agent 分工（调研/合成/编译修复/覆盖率分析/精化）[A7]；几乎所有 coding agent（SWE-agent [D2]、OpenHands [D1]）主循环仍是 ReAct 变体。
- **漏洞挖掘适用性**：适合局部、有明确工具反馈的子任务（修编译错误、调 harness）；**不适合裸跑整个漏洞调查**——无状态机约束时会出现目标漂移和循环（"LLM Parkinsonism" 把这类失效量化为 executive-control failure 与 token-inefficient persistence [B24]）。
- **成本**：低-中。**结论：作为 Skills 内部循环采用，不作为全局控制流。**

### 3.2 Planner / Executor
- **模式**：Planner 产出计划，Executor 逐步执行，可 replan。
- **前沿状态**：长时程渗透测试的最新工作明确用"结构化状态"替代自由文本计划来防止偏离攻击路径（"Staying on the Attack Path"[A28]）；自主渗透 harness 的保证框架主张把 planner 的决策做成可校准、可审计对象 [A27]。
- **适用性**：适合 Mission 层（选子系统、排目标优先级）；计划必须落到结构化 Task Graph 而非自然语言 TODO。[A28 作者观点 + 本文分析]
- **成本**：中（replan 会带来额外 LLM 调用）。

### 3.3 Hierarchical / Supervisor-Worker（多 Agent）
- **前沿状态**：FuzzingBrain V2 是多 Agent（分析/harness/fuzz/复现分工）[A4]；Buttercup 用 Orchestrator 协调 Seed Generator / Fuzzer / Program Model / Patcher [E10]；Anthropic 工程实践推荐"主 Agent 持高层计划，sub-agent 在深任务中用干净 context 大量消耗 token，只回传蒸馏结论" [E1]。
- **适用性**：**这是当前漏洞挖掘的主流答案**，但原因常被误述。真正价值不是"更多智能"，而是 (a) context 隔离（子任务不污染主线）[E1]；(b) 工具权限分层（fuzz worker 不需要写知识库权限）；(c) 失败隔离（一个 worker 崩溃可独立重试）。[本文分析]
- **成本**：高（多 Agent 系统 token 消耗显著上升，成本感知评估显示成本与成功率需要联合优化而非只看成功率 [A31]）。
- **不要照搬的**：CrewAI 式"角色扮演多 Agent"（role-playing prompt 包装）[D22]——没有证据表明角色人设本身提升安全分析质量，反而增加编排复杂度。[本文分析；B19 对安全审计场景 Skills 的实证也提示结构比人设重要]

### 3.4 Reflection / Self-debugging
- **前沿状态**：QuartetFuzz 的"四原则"本质是把 harness 质量保障做成生成-校验闭环 [A8]；Vul4Py 证明必须有外部 oracle（exploit oracle + functional oracle），否则自评不可靠 [A14]。
- **适用性**：LLM 自我反思**不能作为验证手段**，只能作为生成质量改进手段；验证必须外部化（编译器/测试/fuzzer/sanitizer）。[A14 实验事实 + 本文分析]

### 3.5 Search Agent / Long-horizon Agent
- **前沿状态**：AFuzz 用 DPP-MAP 调度器对历史 bug 种子做多样性排序，把"搜索下一个调查什么"形式化为调度问题 [A5]；长时程状态管理见 [A28][B7]。
- **适用性**：漏洞挖掘本质是巨大假设空间上的搜索。**调度与去重（哪些路径已证伪）比单点推理更影响产出**——AFuzz 三个工程挑战（harness 工程、冗余调查、种子调度）全部是关于搜索效率而非模型能力 [A5]。[作者观点，与本文分析一致]

### 3.6 模式选择结论 [本文分析]

```text
全局：显式状态机（MISSION → RECON → … → VERIFY → KNOWLEDGE_UPDATE）
  └─ 每个状态内：受限 ReAct 循环（带工具白名单 + 步数/预算上限）
       └─ 重子任务：派生 sub-agent（干净 context + 结构化返回）
            └─ 验证动作：永远走外部工具 oracle，不走 LLM 自评
```

---

## 4. 角色划分：单 Agent vs 多 Agent vs 流水线 vs 状态机

**为什么不是单 Agent**：仓库级漏洞分析的 context 需求远超窗口（VLoc-Bench 显示仓库级定位本身就是独立难题，500 个真实漏洞、290 仓库、147 CWE 的基准上现有 agent 定位能力有限 [A10]）；单 Agent 还意味着所有工具权限集中，安全边界消失 [B25]。

**为什么不是纯流水线（无 Agent）**：harness 生成 [A7][A8]、crash 根因 [A9]、补丁合成 [A15-A18] 这些环节存在大量不可预知的修复-重试循环，硬编码流水线的失败恢复能力不够；AIxCC 各队最终都引入了 Agent 循环 [A2]。

**为什么不是纯多 Agent 自治群**：渗透测试社区的教训是自由多 Agent 会漂移、会 reward hack（"Every Model Cheats" [A32]；"From Capability to Assurance" 主张 harness 本身需要保证框架 [A27]）；且轨迹可复现性差 [A30]。

**结论（采用：状态机 + 受控 Agent 循环 + 按需 sub-agent）**，理由：
1. 状态机提供 checkpoint/resume 的天然边界（配合 "Resume Means Resume" 对 resume 语义的形式化要求 [B10]）。
2. Agent 循环被限制在状态内，失败爆炸半径可控 [本文分析]。
3. 与全部四个参照系（FuzzingBrain V2、AFuzz、Buttercup、OSS-CRS）的实际形态一致 [A4][A5][E10][A1]——这是**归纳出的共同模式**，不是预设。

任务列出的 11 种角色（Recon/Repository/Code Understanding/Static/Fuzzing/Debug/Crash Triage/Vuln Analysis/Patch/Verification/Knowledge），我们归并为 **6 类 Skill 族**（见 architecture.md 第 7 节），因为过细的角色划分会制造大量协调开销而无对应收益 [本文分析]。

---

## 5. Tool System 设计模式

### 5.1 前沿做法
- **MCP 成为事实标准**：FuzzingBrain V2 用 MCP 承载静态/动态分析工具 [A4]；MCP 官方规范独立成仓 [D3]；企业级 MCP 网关开始处理零信任授权与工具发现问题 [B25]。[事实]
- **工具面向 Agent 设计**：Anthropic 的工具工程文章主张工具描述、错误信息都要为"Agent 可行动化"设计（错误信息应告诉 Agent 下一步能做什么）[E2]。
- **代码导航工具优先于全文检索**：RepoNav 证明把扁平 snippet 列表重组为"文件中心导航脚手架"能显著帮助 Agent 区分同文件内的相似函数 [C1]；Serena 用 LSP 符号级工具服务 coding agent，一年长到 29.9k stars [D12]。
- **安全约束进入工具层**：间接 prompt injection 会通过工具调用链静默改变 Agent 行为，需要 harness 级的 tool-call mediation 校验 [A33]；MCP 生态的零信任授权问题已被形式化 [B25]。

### 5.2 工具对比表（Harness 拟集成工具）

| Tool | 功能 | 输入 | 输出 | Agent 调用方式 | 状态 | Sandbox 要求 |
|------|------|------|------|--------------|------|------------|
| git / git log / blame | 历史与补丁溯源 | repo, 路径/commit | 结构化历史 | 本地 CLI | 成熟 | 只读挂载即可 |
| ripgrep | 词法搜索 | pattern, 路径 | 匹配行 | 本地 CLI | 成熟 | 只读 |
| tree-sitter [D13] | AST/符号/ chunking | 源文件 | CST/符号表 | 库调用 | 成熟 | 无 |
| LSP（经 Serena 类封装）[D12] | 符号定义/引用/调用层级 | 符号查询 | 符号位置 | MCP | 活跃 | 需语言服务器运行时 |
| CodeQL [D15] | 语义查询/数据流 | 查询 + DB | SARIF | CLI | 成熟 | 建库需构建 |
| Semgrep [D14] | 模式扫描 | 规则 + 源码 | SARIF/JSON | CLI | 成熟 | 低 |
| AFL++ [D16] | 覆盖引导 fuzz | harness + seed | crash 目录 | CLI + 持久模式 | 成熟 | 需 CPU 配额/隔离 |
| libFuzzer | 进程内 fuzz | fuzz target | crash/语料 | 编译进 target | 成熟 | 同上 |
| syzkaller [D17] | 内核 fuzz | 描述 + 镜像 | crash 报告 | 外部服务 | 成熟 | 需 VM 池 |
| OSS-Fuzz 基础设施 [D9] | 持续 fuzz | project.yaml | 构建+crash | 复用其镜像约定 | 成熟 | Docker |
| ASan/UBSan/MSan | 动态检测 | 编译选项 | 结构化报告 | 经构建工具 | 成熟 | 随 fuzz/test |
| gdb/rr | 调试/确定性重放 | crash + 二进制 | 回溯/状态 | CLI（受限） | 成熟 | ptrace 权限 |
| 构建系统（gn/ninja/make/cmake） | 构建 | 构建配置 | 二进制+日志 | 经 Adapter | 社区相关 | 容器 |

### 5.3 必须内建的工具横切机制（综合 [E2][A33][B25][A2]，[本文分析]）
Tool Registry（名称/版本/schema 注册）、Tool Discovery（按任务阶段筛选）、Schema 校验（入参 JSON Schema 强校验）、Timeout/Retry/资源限制、Sandbox 分级、Result Normalization（统一 Observation schema）、Artifact 落盘（大结果不塞进 context，存盘+引用）、Tool-call mediation（校验调用与任务意图一致性，防间接注入 [A33]）。

---

## 6. 深度案例：四个必须读懂的系统

### 6.1 AIxCC SoK + OSS-CRS [A2][A1]
- **解决什么**：AIxCC 证明全自主 CRS 可行，但 7 个开源 CRS 全部绑定已不存在的竞赛云基础设施，"离开原团队就跑不起来" [A1]。
- **OSS-CRS 的改进**：把 CRS 技术从竞赛基建中解放，做成本地可部署、可组合、带预算感知资源管理的框架；移植第一名系统 Atlantis 后在 8 个 OSS-Fuzz 项目发现 10 个未知 bug（3 个高危）[A1]。
- **对我们的教训**：**(1) Harness 与运行基建必须解耦**，否则系统随基建死亡；(2) 预算管理（LLM 配额、fuzz CPU）是 orchestrator 的一等职责；(3) "可运行他人系统"是最严格的可复现性检验。[作者观点+实验事实，本文认同]

### 6.2 FuzzingBrain → FuzzingBrain V2 [A3][A4][D26]
- V1（AIxCC 第四名）：自主发现 28 个漏洞含 6 个 0day，修补 14 个；全系统开源并附带 LLM 漏洞检测/修补 leaderboard [A3]。
- V2 针对三个失败模式改进：(1) LLM 报告高误报且不可复现 → **全部漏洞必须 fuzzer 可复现才上报**；(2) 定位粒度：函数级太粗、行级上下文不足 → 提出 **Suspicious Point（控制流为基础的抽象）**；(3) 跨函数依赖推理难 → 逻辑驱动的层级函数分析 + 双层 fuzzing + MCP 工具 + context engineering [A4]。结果：AIxCC 2025 决赛 C/C++ 数据集 90% 检出（36/40）；真实部署在 12 个开源项目发现 29 个 0day 全部被维护者确认，2 个分配 CVE [A4]。[作者报告的实验结果——注意这是作者自报数字]
- **吸收**：可疑点抽象、"可复现才上报"、MCP 工具层。**注意**：90% 是特/定数据集成绩，不可外推为通用检出率。

### 6.3 AFuzz / Agentic Fuzzing [A5]
- **核心思想**：以历史 bug 为种子，Agent 分析根因 → 在代码库别处假设同根因的新场景 → 生成并运行 PoC 验证。能发现触发路径和代码结构完全不同的变体。
- **三个工程挑战**（作者明确指出）：harness 工程（让 Agent 写的 PoC 能跑）、冗余调查（相似根因的种子导致重复劳动 → 用 scenario coverage 去重）、种子调度（大语料下 DPP-MAP 多样性排序）。
- **结果**：V8 上约一个月发现 40 个 bug（3 个重复）、$35,000 赏金、2 个 CVE；用 V8 种子迁移到 SpiderMonkey/JavaScriptCore 又发现 19 个 [A5]。
- **吸收**：**"历史漏洞 → 根因模式 → 变体假设"是我们 Knowledge Base 的核心查询模式**；scenario coverage 去重机制直接进入 Memory 设计。作者也坦承方向早期、存在开放问题——不要把它当作已解决路线。

### 6.4 Buttercup（Trail of Bits）[E10][D11]
- 组件：Orchestrator / Seed Generator / Fuzzer / Program Model / Patcher，AI 辅助 fuzzing 建在 OSS-Fuzz 之上，多 Agent patcher [E10]。最低 8 核 16GB，自带 LLM 预算设置；面向 OSS-Fuzz 兼容的 C/Java 项目。
- **吸收**：组件划分朴素但务实；**局限**：目标面绑定 OSS-Fuzz 生态，这正是"社区无关核心 + Adapter"要解决的事。
- 另见 ToB 2026-09 的两篇工程反思：AI 辅助审计中"先让 Agent 建自定义工具与形式模型再审计"的做法 [E3]；以及对第三方"AI 修补基准"误导性的批评——**警示我们设计 Evaluation 时警惕基准造假** [E3]。

### 6.5 其他值得知道的
- **SyzHarness** [A6]：补丁→内核 bug 复现。LLM 负责综合"参数化 harness"（固定前置搭建逻辑），具体触发值交给 syzkaller 变异；KernelCTF 100 例 78% 复现，50 个 2026-03 后的 syzbot bug 复现 40/50。**启示：LLM 与 fuzzer 的分工边界——LLM 搭脚手架，fuzzer 搜具体值。**[作者实验]
- **KernelDiag** [A9]：内核 crash 根因诊断 Agent，结构化因果推理处理异构证据（syscall/log/crash 报告）。
- **XBOW** [E4]：商业化自主渗透测试（闭源），代表 web 端路线；架构不可得，不引为设计依据，仅作存在性参照。
- **vulnhuntr** [D23]：纯 LLM 静态污点分析（Python 项目），2025-02 后停更。它的停滞与 FuzzingBrain V2"必须动态复现"的转向相互印证：无验证环节的纯静态 LLM 路线难以为继。[本文分析]

### 6.6 Diffract 与访问控制挖掘（Peng / 昆仑实验室，Off-By-One 2026 keynote）[E14]

- **背景**：同一团队 2023 年用微调 Code Llama 做漏洞分类，benchmark 上 24 类中 23 类 >90 分，真实代码上"输出嘈杂、不可行动"。作者归纳七条失败原因，其中三条是架构级的：**缺 threat model**（无安全边界/入口点/安全目标）、**不可验证**（不能运行/调试/验证）、**无持久状态**（单次回答 ≠ hypothesis→evidence→revision）。这与我们 Harness 的 Evidence-First、Finding 生命周期、状态机设计逐条对应，是实战派对同一结论的独立确认。[作者复盘，本文认同]
- **Android 定制系统访问控制挖掘（2025-12～2026-01）**：架构为 **SKILL（人写规则）+ LLM（分析/推理/决策）+ TOOLS（确定性脚本：固件解包/jadx/manifest 扫描/索引/ADB+logcat）**。安全判定拆为两步推理：先"理解行为"（哪些身份/参数/状态导致敏感动作），再"判定越权"。PoC 在真机上 FAILURE→REVISE→RETRY 闭环，失败四类：缺调用顺序、缺前置状态、数据依赖未满足、权限/环境不满足。自报战果：110+ 确认漏洞（Xiaomi/OPPO/Samsung/HONOR/Google），183 份报告，平均 <$1/PoC、约 2 次迭代。[演讲者自报]
- **Diffract（patch→变体挖掘，2026）**：公开 writeup/PoC 做知识冷启动建 KB 与 Skill → **patch-diff → 提取根因 → 蒸馏模式 → 搜索变体 → 构建 PoC → 反馈同时充实知识库与 Skills**。Windows 内核与服务上（Claude Opus 4.6–4.8）自报 200+ 确认漏洞、400+ 报告。作者直言"愿意烧足够 token 就能拿到大量 bug"。[演讲者自报]
- **吸收**：(1) 变体挖掘管线比 AFuzz 多两个要素——writeup/PoC **知识冷启动**与**技能双反馈**（不止知识库），我们 §7 Skill 族与知识蒸馏管线（architecture.md §13/§18）已对齐；(2) 两步推理模式进入 prompt 工程（engine.md §1.2）；(3) PoC 失败四分类进入 Failure Recovery（engine.md §5.2）；(4) 缺 threat model 是其失败首因——我们据此把 Threat Model 提升为 HYPOTHESIS 状态的一等输入（architecture.md §15/§6）。[本文分析]
- **不照搬**：其流程中人工作用仍重（选攻击面、建 harness/skill、验收结果）；且战果数字未经同行评审，仅作主张级证据。[本文分析]

### 6.7 Quarkslab 漏洞研究工作流（From AI Agents to RCE，2026-09）[E15]

- **形态**：面向审计冷启动的**双层架构**。确定性核心 = 代码图索引（FreeRDP 13,506 函数 / 3,105 类型 / 31,705 调用边，含为已解析函数指针生成的合成边）+ 静态污点（源→危险 sink）+ 一组更窄的"透镜"（已知 CVE/CWE 模式 + 目标特定检查）；Agent 层站在其上形成假设、读取核心输出、研判真实性与驱动 PoC。**核心刻意调成"召回优先"（过产）**，因为"从未生成的线索永远无法找回"；Agent 层的职责是"吸收宽搜索必然产生的噪声"，让研究者只看到幸存者。[工程实践]
- **八阶段**：`graph（索引）→ recon（结构转攻击面：组件/暴露度/threat model/屏障图/有序切片列表）→ slicing（收敛到单假设；可达性查询产出 9–67 文件工作集）→ analysis（污点+模式透镜；taint 跑两遍——先通用源/汇，再 Agent 识别目标特定词汇如流操作宏/读宏/分配包裹后重跑）→ triage（聚类 130→36，20 real & reachable）→ poc（逐候选取 ASan harness 使幸存者发射）→ chain（两个弱原语是否等于一个强原语；仅 validated 进）→ exploit（独立 harness + 逐门验证 + 人工干预）`。[工程实践]
- **可复现性立场**："核心是可复现的；Agent 层不是也不需要——它只需要可审计。" 引擎对跨对象生命周期的可疑数据流**分开报告而不是虚构一条 data-flow 边**（f-007/f-005 分报，交由 triage 合流）——与我们 Evidence Provenance 的"不发明证据"一致。[工程实践/方法论主张]
- **人机分工**：研究者**在阶段之间、不在阶段之内**工作，且可从任意阶段进入（不假设前序由系统执行）。exploit 阶段 2 次人工干预（从泄露推导 libc base、组装 payload）。切片排名只提供有序搜索空间（相关切片位列 166/109 of 304，机械排名无法覆盖"为何该组件对研究者有趣"）。[工程实践]
- **生产配置验证教训**：路由令牌溢出 PoC 仅在 `WITH_VERBOSE_WINPR_ASSERT=OFF`（Debian/Ubuntu 构建配置）下触发——**验证必须匹配真实部署构建**，否则可能验证的是被断言救下的错误二进制。[工程实践]
- **吸收**：(1) 确定性核心 + Agent 层的分工进入架构（architecture.md §3 增 Lens/Deterministic Core）；(2) 切片（reachability 工作集）与 chain（原语链式组合）补入状态机（§6 CHAIN）；(3) recon 产物扩展为 threat model/屏障图/有序切片列表（§15/§22）；(4) taint 两遍 + 目标词汇反馈进入静态分析 skill（§7/§18）；(5) exploit 独立 harness + 门控进 Skill 族（§7）；(6) 生产配置一致性进入验证管线（§23）。[本文分析]
- **不照搬**：其确定性核心需要预建整个代码库图 + 静态污点能力，是我们 MVP 之后的分阶段增强而非首日目标；其战果为单目标单次自报，仅机制可移植（sources.md 不确定性声明 7）。[本文分析]

### 6.8 GitHub Security Lab Taskflow Agent [D28]

- **形态**：基于 OpenAI Agents SDK 的**声明式多 Agent 工作流引擎**（YAML grammar，Pydantic 校验 + Jinja2 渲染），CLI 即服务：`-p` 人设 / `-t` taskflow / `-m` 模型配置 / `-g` globals / `--resume` / `--lint`。任务 = Agents（personalities）+ user_prompt + model + toolboxes（MCP 服务器配置）。[工程实践]
- **编排原语**：`must_complete`（必需任务失败则中止，默认 false）、`if` 条件执行（GitHub-Actions 语义，未定义即跳过）、`repeat_prompt` + `over`（对可迭代结果逐项并行）、`capture: response|tool_result`、类型化命名输出（JSON Schema 严格校验，fan-out 时按分支校验）、`run:` shell 任务、`exclude_from_context`（大 iterable 不进 model context）。[工程实践]
- **会话恢复**：任务级 checkpoint；任务在重试耗尽后保存会话，`--resume <id>` 自最后一个成功 checkpoint 继续，恢复时跳过已完成任务并还原跨任务输出——与 [B10] 的 resume 语义在工程上对齐。[工程实践]
- **工具授权最小形态**：toolbox 声明 MCP server（stdio/streamable）+ `confirm:` 白名单（危险工具执行前需终端确认）+ `headless: true` 自动放行；MCP 传输支持 stdio/SSE/streamable HTTP；多后端（openai_agents / copilot_sdk 带按工具权限门 / anthropic_sdk），per-task、per-model 都可路由。[工程实践]
- **安全审计实证示例**：`CVE-2023-2283` 示例流 = memcache 清缓存（headless）→ CodeQL DB 审计（`c_auditer` 人设 + codeql toolbox，`must_complete: false`，要求 Agent 记 `notes` 键、逐条列函数、禁止 list_functions、自主完成）→ 取回 notes。memcache/logbook 即"任务间共享的结构化记忆"。[工程实践]
- **吸收**：(1) mission.json/Task Graph 以"taskflow-as-code"为参考语法（architecture.md §4/§30）；(2) 任务级 checkpoint/resume 反哺我们的事件溯源设计（§6）；(3) `must_complete`/`if`/类型化输出进入 Task Graph 语义（§4）；(4) confirm 白名单进入 Mediation Gateway 授权矩阵（§8/§27）；(5) 多后端 + per-task 模型路由支持我们的模型降级链（§26）。[本文分析]
- **不照搬**：它只做"编排"，本身无漏洞挖掘能力（无状态机、无证据语义、无 KB）；审计 prompt 质量完全依赖人工书写——我们仍需 Skill/KB/Evidence 三层支撑。[本文分析]

### 6.9 Librarian：库升级不兼容修复（ISSTA 2026，复旦）[A39]

- **问题域**：TPL 升级引入 API 破坏性变更 → 客户端不兼容错误。既有路线两类都有硬伤——**API migration**（Meditor/LibCatch：预定义迁移模式）模式覆盖不足；**API recommendation**（SemDiff/RepFinder/RefactoringMiner/Aura：只推荐替代 API）忽略客户端用法上下文、且需人工改写。作者归纳两个架构级局限：**L1 修复模式不足**（不是所有错误都能用"换 API"修复）、**L2 对破坏 API 用法上下文不敏感**。[论文正文]
- **三阶段方法**：
  1. **客户端侧**（Phase 1）：JDT 类型绑定 AST + 库 JAR 定位错误（4 元组 ⟨类型,行,消息,签名⟩）；启发式修复顺序（先父类后子类、类级→方法级→字段级，抑制级联错误）；对错误语句做**双向（前向+后向）过程间数据流切片**（Soot + 调用图扩展 caller/callee）得到 `Err_ctx`，只保留修复相关语句。
  2. **库侧**（Phase 2，三类修复提示）：**Signature Change** `Diff_sig`（RefactoringMiner 识别重构操作→更新后 API）；**Deprecated JavaDoc** `Dep_doc`（@Deprecated + 说明"改用 XXX"）；**Usage.Change** `Diff_ctx`（最有价值：找出**shadow API**——库内调用该破坏 API 的 API，用 RefactoringMiner 映射新旧版本、GumTree 做 AST 语句映射、再各做双向切片得到 ⟨S_shadow, S_shadow'⟩；用 **CodeBERT**（克隆检测预训练）对库侧用法上下文与客户端上下文算语义相似度，取 top-1）。预研：91.4% 的升级在库内可提取 ≥1 类提示；Usage.Change 覆盖/唯一性 242/96（of 254/102）远高于 Sign.Change（76/5）与 JavaDoc（30/1）。
  3. **生成 + 细化**（Phase 3）：提示 = 系统角色（语言/库/新旧版本）+ 客户端上下文（**剪枝后的代码文件**——只留含切片语句的方法/字段 + 错误语句 + 错误消息）+ 库侧三类提示 + 任务（只输出 fenced 修复代码）。应用后用**客户端编译反馈**迭代：错误指纹（错误语句+前后语句白空归一）容错行号漂移；原错误仍在→原提示重提（τ_max=3）；修好但引入新错误→对新错误重跑定位+提示提取，并把**前次修复并入新提示**（增量提示）。[论文正文]
- **结果量级**（作者自报，Java）：278 升级/190 项目/2,871 错误/166 库（33× 覆盖）；Fix_up 84.2%（234/278）、Fix_er 83.9%（2,410/2,871），超最佳 SOTA（LibCatch 57.9%/59.7%）≥45.3%/40.5%，超最佳基线 LLM（GPT-5-mini 56.5%/57.2%）≥49.0%/46.9%；消融排序：**去全部提示 −17.3/−27.2pp > 去 Usage.Change −15.5/−19.6pp > 去细化 −13.3/−11.1pp > 去切片 −11.2/−18.8pp**；后训练截止 20 样本 75%/78.7%（无数据泄漏）；57 PR 提交 32 合入（2 条列入后续版本）；人工研究：修复耗时较 RefactoringMiner/LibCatch/GPT-5-mini 降 83.0%/67.6%/61.1%；成本 $4.30/278 样本 ≈ $0.015/样本（切片把 prompt 2.5K→1.1K，−56%）。[作者实验]
- **失败模式与限界**：幻觉修复（能过编译但语义错）与复杂语义变更（行为变化需 pre/post 处理逻辑）两类未收敛的少数；运行时（behavioral）不兼容仅约 <2.3% [24] 未被覆盖；shadow API 在重度重构下映射失配；仅 Java。[论文正文]
- **吸收**（与前六节的叠加）：(1) "修复提示 = 库侧用法上下文变更"是可库化的 KB 修复提示资产（architecture.md §13/§18，知识库能力统并入 KB 设计），CodeBERT 式轻量语义排序而非 LLM；(2) 双向切片 = 发现侧（Quarkslab [E15]）与修复侧（Librarian）一致的上下文单元/成本杠杆；(3) 编译反馈细化循环 + 错误指纹 + 增量提示 = 我们修复 Skill 的原型（architecture.md §7/§21/§23）；(4) Fix_up/Fix_er 指标进入评测（§24）；(5) 对 OpenHarmony 三方库升级（third_party_*）有直接价值（§18/§32）。[本文分析]
- **不照搬**：其基础设施绑定 Java 静态分析工具链（JDT/Soot/RefactoringMiner/GumTree），且只处理编译级；作为我们"库升级修复"能力的参考实现而非直接依赖（语言面先 Java/C 差异化）。[本文分析]

---

### 6.10 2026-10/11 增量检索：对抗修复、成本、基准失真与确定性门（第二轮检索，2026-11-04）

> 本节为第二轮检索（窗口 2026-10-01 ~ 2026-11-04）新增编号 A40–A61 / B26–B39 中与"Harness 形态"直接相关的代表作。它们的共同主线：**修复已进入对抗性验证、成本是一等指标、漏洞挖掘基准本身在被校准、约束执行在确定性化**。完整编号与证据分级见 sources.md。

**1. 成本第一次被精确归因——代码定位/理解是 token 黑洞（A40 AVRI）**
- 对 200 条 CyberGym 漏洞挖掘轨迹做编码审计：**代码定位/理解 + 漏洞推理/触发器设计合计占失败 run 的 60.4% token**；四种效率方法里只有 **24.4%** 的配对比较能在降本的同时保住成功率。[事实（论文实验）]
- **吸收**：成本预算不能按"阶段"摊派，要按"认知活动"摊派——Investigation 阶段默认给足 Context Budget，效率手段（压缩/检索/切片）以"降本且保效"为入选门槛而非常态默认。（architecture.md §11/§24，对应 evidence-matrix M56）[本文分析]

**2. 修复 = 对抗性验证问题（A41 P2Patch）**
- 对抗修复循环：exploitation agent 构造 Proof-of-Exploitability（PoV）→ patching agent 修复 → exploitation agent 再攻击。101 个 C/C++/Java CVE 中 **41% 的对抗 run 在补丁已阻断原 PoV 后仍发现变体 exploit**。[事实（作者实验，101 CVE 数据集）]
- **吸收**：我们的"修复完成"判定必须从"原 PoC 不再触发"升级为"对抗回归通过"（补丁后重跑变体路径）；修复 Skill 与验证管线（architecture.md §7/§21/§23）内置对抗性回归门。（对应 M57）

**3. open-weight 并行 + 里程碑门控（A42 DoGNAVY-Exploit）**
- stage-aware 分解（recon → 识别 → 组装 等阶段）+ **里程碑门控**（每阶段以可判定里程碑决定是否放行下一阶段）+ 分层规划/执行 + 共享结构化记忆；用 open-weight 模型并行逼近前沿单模型效果并提升扩展性。[作者实验]
- **吸收**：与 StateGate [B33] 同向——**门控是降低不确定性、把并行成本投入高价值阶段的机制**；可与我们的状态机门（architecture.md §6）合流（对应 M62）。

**4. 技能的一次大规模实证（A47 SKILL-SIF）**
- 37 技能 × 4 模型 × 100 个 Linux 内核漏洞 = **14,800 runs**；函数级检测 24.4%、语句级 18.3%、漏洞分类 15.7%（**绝对数字很低**：技能不是万能）；但失败归因六类后，SKILL-SIF 使"未见过漏洞全正确检测"从 2% → 16%（8 倍）——**由失败驱动的技能迭代是有效机制，技能库不是静态资产**。[事实（作者实验）]
- **吸收**：技能以"失败归因 → 修订 → 重估"为生命周期（architecture.md §7 Skill Registry 的提案制修订），不把技能命中率当静态常数。（对应 M58）

**5. Harness/上下文供给效应对不同模型档位不对称（A48）**
- 24 种模型-runner 配置 × 265 个根因；最佳两-run 配置覆盖 60.4%；**CodeQL 衍生的调用图上下文把中小模型提产 20–86%，对前沿模型仅 2%**；低成本强模型可同性能数量级降本。[事实（作者实验，作者自报）]
- **吸收**：上下文供给按模型档位分级——中小模型多吃结构化上下文，前沿模型少喂避免干扰；与 §4.6 Human-in-the-loop 档位分工 [E14] 一致，共同支撑"确定性上下文供给可配置"。（对应 M59）

**6. 修补基准失真警示（A46，与 A58/A59 互证）**
- LLM 修补基准三类失真源：agent / framework / dataset；112 个 C/C++/Go/Rust 历史 bug 上 developer-test 通过率低且**不随模型提升**——"抑制症状而非治愈根因"。[事实（作者实验）]
- 与训练数据归属研究互证：受控训练暴露单次罕见被识别、但 collection 级可达 80% power [A58]；后训练数据检测的现实大尺度基准上最好方法 AUC 仅 0.529 近随机 [A59]——**基准分数受污染/记忆影响的既有怀疑，需要 provenance 与血缘方法对冲**。（对应 M60）

**7. LLVM-IR 图数据库：确定性静态分析的全新形态（A54 APG）**
- 把 LLVM-IR 建成图数据库，提供 38 个原子查询能力；首轮查询生成 **35/38 成功率 >50%（其中 13 个 100%）**，812 个 C/C++ 缺陷修复更准，输入 token 减 90.8%。[作者实验]
- **吸收**：这是"确定性核心"的一种低成本落地——把静态分析做成图上原子能力而非整段工具链，可作为我们切片/基本面分析的补充实现参考（architecture.md §3/§14）。（对应 M65）

**8. exploit-chain 图推理外部化（A50 ChainGraph）**
- 用属性图（Neo4j）把 exploit chain 推理外部化：finding/步骤/凭据/资产作为带 pre/post-condition 边的类型化节点，五操作符问题形式化；实证把 3 个孤立 Medium 链接为 Critical。[作者实验]
- **吸收**：链式利用（Quarkslab [E15] 同方向）可进一步图结构化——pre/post-condition 是链的契约，与我们 CHAIN 状态的"仅 validated 进链"门一致；未来可把 condition 图作为确定性层资产。（对应 M66）

**9. 约束执行的确定性化（B33 StateGate / B31 RuntimeTickets）**
- StateGate 把语义约束编译为 state file + validator + orchestrator 的确定性符号门（约束内容与文本载体解耦），vulnerability-discovery 100% 执行闭合 [B33]；RuntimeTickets 把技能安全义务写成逐条引用源码行的确定性协议、运行时门由确定性解码器执行不依赖 LLM [B31]。[作者方案]
- **吸收**：高价值约束（状态机转移、外发副作用）一律下沉为确定性门（architecture.md §6/§27），Agent 只处理剩余语义。（对应 M62/M63）

**10. 其余第二轮条目（A49–A61 / B35–B36，均已入 sources.md，简要归类）**
- **可验证 exploit 合成**：Ulysses 以独立观察成功的 Proof-of-Exploitability 作为合成 Web exploit 的验收（WebExploitGym 10/25 验证成功、发现 4 个未见 PoE）[A49]（M70）——exploit 验收必须是"可测量的成功"而非模型自评，与 Quarkslab 逐门验证 [E15] 同向。
- **并行编排与对抗反馈**：NeuroSploit 以多 agent + playbook 覆盖整条攻击链 [A51]（M71）；AgentTrap 实证渗透 agent 会被状态化 honeypot 反馈欺骗与引导（哨兵端点+伪装+行为升级）[A52]（M72）——**工具回显不可全信**，安全边界要假设对手会对抗 Agent 本身（architecture.md §27-1 扩展）。
- **假设推断与构建恢复**：Creed 推断开发者安全信念、找违背信念的条件（能发现时序侧信道）[A53]（M73）；RELAY 实证 OSS-Fuzz 历史案例 69.7% 因环境衰减无法重建验证、重复失败症状可一次诊断并规则复用 [A55]（M74）——build/fix 管线要记录环境指纹并复用失败诊断。
- **披露与硬件在环**：FedTrust-CVDv2 把 AI 发现漏洞的协调披露拆为证据验证/跨组织协调/人工治理/权限审计四分离 [A56]（M75）；5uGUE 在 5G COTS 设备上做硬件在环 agentic fuzzing（12.8× 总 crash）[A57]（M76，作者自报）——后者是设备侧（含 OpenHarmony 设备面）fuzzing 的编排参照。
- **评测与审计侧**：B35 审计发现行为检测器"静默改写工具输出"是标签/真相分歧的关键失效——**评测标签本身是测量产物**（M78）；B36 论证 agent 推理/决策/工具调用随会话消失（ephemeral insider threat），呼吁 agentic provenance 标准（M79）——观测必须在会话消失前固化（architecture.md §25）。

---

## 7. Agent / Harness 对比总表

| 项目 | 类型 | Agent Architecture | Tool Use | Memory | Context | Security Capability | 优点 | 局限 |
|------|------|-------------------|----------|--------|---------|--------------------|------|------|
| Buttercup [E10] | CRS（AIxCC） | Orchestrator + 专职组件 + 多 Agent patcher | OSS-Fuzz 流水线、多供应商 LLM | 弱（任务内） | 组件内自管 | 发现+修补 C/Java | 工程完整、开源、可本地跑 | 绑死 OSS-Fuzz 生态；无跨任务知识 |
| FuzzingBrain V2 [A4] | 多 Agent 漏洞发现 | 多 Agent + 层级函数分析 | MCP 静态/动态工具 + 双层 fuzz | 任务内 | 明确的 context engineering | 发现+复现，0day 产出有实证 | Suspicious Point 抽象；强制可复现 | 数据集成绩不可外推；依赖 OSS-Fuzz |
| AFuzz [A5] | Agentic fuzzing | 四阶段 Agent 流水线 + 调度器 | PoC 生成执行 | scenario coverage（去重记忆） | 种子驱动 | 逻辑 bug 变体发现 | 变体发现能力强；调度/去重形式化 | 作者自承早期；成本高（一个月 V8） |
| OSS-CRS [A1] | CRS 运行框架 | 组合现有 CRS | 预算感知资源管理 | — | — | 运行/组合 CRS | 解耦基建的思想范本 | 本身不是新分析能力 |
| oss-fuzz-gen [D10] | Harness 生成 | LLM 生成 + 评测循环 | OSS-Fuzz 构建 | — | 项目级 | fuzz target 生成 | 与 OSS-Fuzz 深度集成 | 只解决 harness 生成一环 |
| SWE-agent [D2] | 通用 SWE agent | ReAct + ACI（agent-computer interface） | shell/编辑器 | 弱 | 轨迹压缩 | 修复 issue；README 明确提及 offensive cyber 用途 | ACI 设计影响深远 | 非安全专用；验证靠测试 |
| Quarkslab workflow [E15] | 生产漏洞研究工作流 | 确定性核心（图+污点+透镜）+ Agent 层分阶段流水线 | 代码图/切片/taint/lenses/ASan harness | 任务内 | 切片级隔离 | 发现+复现+链式利用（FreeRDP 2 个 RCE 原语） | 全生命周期实证；可审计；人机分工清晰 | 代码图基建前置成本高；战果单目标单次自报 |
| Seclab Taskflow Agent [D28] | 声明式 Agent 编排引擎 | YAML taskflow + 多 Agent + MCP toolboxes | MCP 工具（codeql/memcache/logbook/github） | 任务间共享（memcache） | 任务级 | 承载人工书写的审计流（CVE-2023-2283 示例） | 编排原语完整（checkpoint/if/typed outputs）；开源可审计 | 非漏洞挖掘系统：无状态机/证据/KB；能力取决于人写 prompt |
| Librarian [A39] | 库升级不兼容修复 | 三阶段：双向数据流切片取客户端用法上下文 + 库侧三类修复提示（签名变更/弃用 JavaDoc/用法上下文变更，CodeBERT 选 top-1）+ 编译反馈迭代细化 | JDT/Soot 切片 + RefactoringMiner/GumTree 映射 + CodeBERT 排序 | 提示内 few-shot | 破坏 API 用法上下文 + 库侧提示 | 修复 TPL 升级破坏性变更：Fix_up 84.2%、Fix_er 83.9%（自报）；57 PR 32 合入 | 机制可完全迁移（切片/提示/细化）；成本 $0.015/样本；有公开基准与代码 | 仅 Java、仅编译级、runtime 不兼容与复杂语义变更未覆盖 |
| PCREQ [A37] | 依赖兼容性推理（Python） | VCI+CCI 分层 + 迭代调版本 | 冲突检测 + API 用法提取 | 无 | 项目级 | 生成兼容 requirements（94.03% 自报） | 版本+代码双层；REQBench 可复现 | 面向 Python/依赖解析，不产漏洞分析 |
| OpenHands [D1] | 通用 SWE agent 平台 | 事件流 + 多 agent 委派 | CodeAct（代码即动作）+ MCP | 有（实验性） | 事件流截断/摘要 | 通用开发 | 生态与评测完善 | 安全验证需自建 |
| XBOW [E4] | 商业渗透 Agent | 闭源 | 闭源 | 闭源 | 闭源 | web 渗透 | 产品化程度高 | 不可审计、不可复现 |
| vulnhuntr [D23] | 单 Agent 静态分析 | 单 Agent 污点链推理 | 仅读代码 | 无 | 逐函数喂入 | Python web 漏洞候选 | 思路简洁 | 无验证；停更；误报高 |

---

## 8. 提炼的共同架构模式（Step 5 归纳）

1. **候选/确认分离**：静态/LLM 只产 candidate；动态执行（fuzz/PoC/sanitizer）产 evidence；Finding 状态机管理晋升。[A4][A13][A14][A5]
2. **LLM 搭脚手架、fuzzer 搜数值**的分工边界。[A6][A4][D10]
3. **历史漏洞是最好的人设**：种子/根因模式驱动假设生成。[A5][A35]
4. **结构化状态 > 自然语言计划**，长时程任务尤其如此。[A28][B10]
5. **预算与调度是 orchestrator 一等职责**（LLM 成本 + fuzz 算力 + 种子选择）。[A1][A31][A5]
6. **可复现性是交付物的一部分**：任务+commit+环境+工具版本+配置五元组。[A1][A24][A2]
7. **Harness 本身是被研究对象**：SWE agent 的 harness 效应实证表明同一模型换 harness 表现显著不同——harness 设计与模型能力解耦评估 [B1]；间接注入要求 harness 做 tool-call mediation [A33]。
8. **知识沉淀普遍缺失**：除 MemRepair/EvoRepair 等修复侧工作 [A16][A18] 外，发现侧几乎没有跨任务知识系统——**这是我们 Harness 的差异化机会**。[本文分析]
9. **确定性过产 + Agent 吸收是控制"研究者注意力"的可运行分工**：核心层保召回（过产不被惩罚），过滤与研判交给 Agent/harness 层，研究者只看幸存者（curl 关闭赏金的反面教训：噪声消耗的最稀缺资源是注意力）[E15]。
10. **切片是长时程调查的分而治之单元**："没有 Agent 能在整个仓库范围内良好推理"；以可达性从攻击面入口收敛出工作集，再逐切片分析/验证 [E15]。
11. **链式利用是正式阶段而非事后创意**：仅 validated 的弱原语进入 chain 阶段，组合为强原语后才交给 exploit harness [E15]。
12. **任务图可以（也应当）是声明式、版本化的资产**：GitHub Actions 风格的 YAML taskflow + 任务级 checkpoint/resume 是被工程验证的编排形态 [D28][E15]。
13. **修复提示是用法上下文敏感的**：Librarian 证明"从库代码库提取的同 API 用法示例（语义 few-shot）"优于预定义迁移模式与 API 推荐启发式 [A39]；编译反馈（client 项目）是廉价且有效的修复细化 oracle——这与发现侧"证据必须挂在工具执行上"同构，只是 oracle 从 sanitizer 换成了编译器。[作者实验，全文通读]
14. **上下文切片是提示工程与成本控制的双重杠杆**：Librarian 用双向（前向+后向）过程间数据流切片把提示从 2.5K 降到 1.1K token（−56%），且去掉切片使修复率掉 11.2/18.8pp——"给 LLM 最少但语义完整的相关代码"在发现侧（Quarkslab slicing [E15]）与修复侧（Librarian [A39]）都成立。[作者实验，全文]
15. **修复循环要有可判定的终止/继续信号**：Librarian 用"错误语句+前后语句的白空归一拼接"做错误指纹，容错行号漂移；修复引入新错误时带上前次修复上下文再入提示（增量提示）——这是我们修复 Skill 的循环控制原型 [A39 全文]。

16. **成本是一等指标，且按认知活动归因**：代码定位/理解 + 漏洞推理/触发器设计占失败 run 60.4% token，仅 24.4% 效率方法降本保效 [A40]——与 <$1/PoC [E14] 互证，成本预算按"认知活动"而非阶段摊派，效率手段以"降本且保效"为入选门槛。[事实（A40）+本文分析]
17. **patch 本身是新的攻击面**：修复不是终点而是下一轮攻击的起点——41% 对抗 run 在补丁阻断原 PoV 后仍发现变体 [A41]；"对抗回归通过"才是修复完成的判定。[事实（作者实验）]
18. **证据追踪正在双向化**：不只记录"为什么判定有漏洞"（forward），也记录"为什么判定已修复"（backward）——AVRI 的 Bidirectional Evidence Trace [A40]、EviRepair 的证据收集/一致性验证/评审三环 [A44]、ExploreRepair 的多探索 agent 证据汇聚 [A43] 共同指向**证据模型要支持正反两方向**。[作者方案+实验]
19. **确定性上下文供给按模型档位分级**：CodeQL 衍生的调用图上下文对中小模型 +20~86%，对前沿模型仅 +2% [A48]——给中小模型"喂结构"，给前沿模型"导盲区"，与档位化人工分工 [E14] 同构。[事实（作者实验）]
20. **技能由失败驱动自改进**：SKILL-SIF 14,800 runs 实证技能绝对命中率很低（函数级 24.4%），但失败归因驱动的修订使未见过漏洞全正确检测 2%→16%（8 倍）[A47]——**技能库必须带失败归因与修订生命周期**，而非静态黑名单。[事实（作者实验）]
21. **约束执行确定性化**：语义约束编译为确定性符号门（StateGate [B33]）、技能安全义务用确定性协议+运行时门（RuntimeTickets [B31]）——高价值约束一律下沉为可验证门，Agent 只处理剩余语义；与"确定性核心 + Agent 层"[E15] 一脉相承。[作者方案]

---

## 9. 明确不应该照搬的设计

- **角色扮演式多 Agent**（CrewAI 风格人设）：无证据收益，增加编排面 [本文分析]。
- **纯分类/检测模型路线**（微调模型直接判"这段代码有没有漏洞"）：Peng 的 2023 失败案例实证——benchmark 高分、真实代码不可行动；根因是分类≠漏洞挖掘、CVE 特征≠安全不变量、缺 threat model 与验证环节 [E14]。本 Harness 不做"代码进、判决出"的任何入口。
- **LLM 自评即验证**：被 PatchBench/Vul4Py 的 oracle 设计否定 [A13][A14]。
- **端到端自由 ReAct 跑全生命周期**：长时程漂移与成本失控 [A28][B24]。
- **把 CVE/NVD 元数据当 ground truth**：NVD CWE 标签大规模语义审计显示其标签可靠性有问题 [A23]；漏洞数据制品的质量问题被系统研究 [A22]。知识库必须保留 provenance 并允许冲突标注。
- **绑定单一社区基建**（如直接 fork OSS-Fuzz pipeline 当 Harness）：OSS-CRS 的教训 [A1]。
- **全自动"一键漏洞挖掘"（无人阶段间门）**：Quarkslab 明确把研究者放在阶段之间而非阶段之内，并把切片排名定位为"有序搜索空间"而非裁决；机器无法覆盖"为什么这个组件对研究者有趣"（相关切片排 166/109）[E15]。我们保留三道不可关闭人工门的理由再加一条实证依据。
- **为验证而验证（忽略真实构建配置）**：PoC 在非生产构建配置下通过=验证了错误的二进制（FreeRDP 断言配置差异实证 [E15]）；我们的 Verification Pipeline 必须把构建 flags 作为 run_manifest 的一部分并设置"生产配置一致性门"。
- **直接照搬 Quarkslab 的全仓代码图 + 静态污点基建作为 MVP**：其确定性核心需要完整图索引/污点/透镜工程，是分阶段增强目标，不是 OpenHarmony MVP 的首日范围（architecture.md §31）[本文分析]。
