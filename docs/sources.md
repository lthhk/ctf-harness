# sources.md — 来源清单与证据分级

> 本文件累计两次检索：**2026-09-29**（初版，窗口 2026-03-29 ~ 2026-09-29）与 **2026-11-04**（本轮增量更新，窗口 2026-10-01 ~ 2026-11-04，A40+/B26+ 为该轮新增）。所有 arXiv 条目均通过 arXiv API 实时检索并核对了标题、日期与摘要；GitHub 项目数据（star 数、最近 push 时间）来自 GitHub REST API 当日返回值；工程博客中标注 "已抓取" 的条目表示当日抓取并阅读了正文/索引，"未能在线验证" 表示目标站点在本次检索环境中不可达，仅作为公认的历史文献引用（均早于检索窗口，属 Foundational）。
>
> 检索边界说明：**RAG/检索增强方向（C 类编号）不再主动更新**——架构中的知识库（KB）设计与代码图/符号检索能力保留（见 architecture.md §13/§14），但不追逐通用 RAG 学术进展；C 类编号保持不动供历史追溯。OpenHarmony 安全公告（E7/E8）已于 2026-11-04 复检，截至检索日仍无 2026 年新公告（详见 E7）。
>
> 标签约定：
> - **Foundational**：早于 2026-03-29，但为当前架构的基础组件。
> - **Recent**：2026-03-29 ～ 2026-08-31 之间发布/更新。
> - **Frontier**：2026-09 月及之后发布，代表当前最前线（2026-10/11 条目为 2026-11-04 增量检索新增）。
> - **Engineering Practice**：来自工程博客、官方文档、开源仓库的实践性资料。

---

## A. Agentic 漏洞挖掘 / 安全 Agent（论文）

| # | 来源 | 日期 | 标签 |
|---|------|------|------|
| A1 | OSS-CRS: Liberating AIxCC Cyber Reasoning Systems for Real-World Open-Source Security — https://arxiv.org/abs/2603.08566 | 2026-03-09 | Recent |
| A2 | SoK: DARPA's AI Cyber Challenge (AIxCC): Competition Design, Architectures, and Lessons Learned — https://arxiv.org/abs/2602.07666 | 2026-02-07 | Recent（略早于窗口，AIxCC 一手系统分析，保留） |
| A3 | All You Need Is A Fuzzing Brain: An LLM-Powered System for Automated Vulnerability Detection and Patching — https://arxiv.org/abs/2509.07225 | 2025-09-08 | Foundational（AIxCC 决赛第四名系统） |
| A4 | FuzzingBrain V2: A Multi-Agent LLM System for Automated Vulnerability Discovery and Reproduction — https://arxiv.org/abs/2605.21779 | 2026-05-20 | Recent |
| A5 | Agentic Fuzzing: Opportunities and Challenges（AFuzz）— https://arxiv.org/abs/2605.10074 | 2026-05-11 | Recent |
| A6 | SyzHarness: Patch-Based Kernel Bug Reproduction with LLM-Synthesized Fuzzing Harnesses — https://arxiv.org/abs/2609.23889 | 2026-09-20 | Frontier |
| A7 | Coverage-Guided Multi-Agent Harness Generation for Java Library Fuzzing — https://arxiv.org/abs/2603.08616 | 2026-03-09 | Recent |
| A8 | Quality-Assured Fuzz Harness Generation via the Four Principles Framework（QuartetFuzz）— https://arxiv.org/abs/2605.21824 | 2026-05-20 | Recent |
| A9 | KernelDiag: Agent-Based Root Cause Diagnosis for Kernel Crashes — https://arxiv.org/abs/2607.17722 | 2026-07-20 | Recent |
| A10 | Vulnerability Localization Benchmark: Measuring Agentic Security Analysis at Repository Scale（VLoc-Bench）— https://arxiv.org/abs/2609.15939 | 2026-09-14 | Frontier |
| A11 | VulContextBench: A Benchmark for Security Context Retrieval in Coding Agents — https://arxiv.org/abs/2609.32601 | 2026-09-26 | Frontier |
| A12 | VEX-Bench: Benchmarking LLM Agents for Assessing Exploitability of Software Supply Chain Vulnerabilities — https://arxiv.org/abs/2609.08040 | 2026-09-07 | Frontier |
| A13 | PatchBench: Evaluating AI Agents for Vulnerability Patching — https://arxiv.org/abs/2609.04075 | 2026-09-03 | Frontier |
| A14 | Vul4Py: Benchmarking Automated Vulnerability Repair in Python with Paired Exploit and Functional Oracles — https://arxiv.org/abs/2608.00692 | 2026-08-01 | Recent |
| A15 | AgenticRepair: Multi-Faceted Program Context Engineering for Agentic Vulnerability Repair — https://arxiv.org/abs/2607.29422 | 2026-07-31 | Recent |
| A16 | MemRepair: Hierarchical Memory for Agentic Repository-Level Vulnerability Repair — https://arxiv.org/abs/2605.17444 | 2026-05-17 | Recent |
| A17 | RAVEN: Agentic RAG for Automated Vulnerability Repair — https://arxiv.org/abs/2606.22647 | 2026-06-21 | Recent |
| A18 | EvoRepair: Enhancing Vulnerability Repair Agents Through Experience-Based Self-Evolution — https://arxiv.org/abs/2605.30105 | 2026-05-28 | Recent |
| A19 | Detecting Vulnerability-Inducing Commits via Multi-Stage Reasoning with LLM-Based Agents（VIC-RAGENT）— https://arxiv.org/abs/2607.05772 | 2026-07-07 | Recent |
| A20 | CLEAR: Causal Context-Based Agentic Reasoning for Vulnerability Detection — https://arxiv.org/abs/2608.03134 | 2026-08-04 | Recent |
| A21 | EntailLLM: Verifying LLM-Generated Vulnerability Discovery Paths with Domain Knowledge via Logic Programming — https://arxiv.org/abs/2608.01763 | 2026-08-03 | Recent |
| A22 | The Data Problem in Software Vulnerability Analysis: Artifacts, Quality, and Consumption — https://arxiv.org/abs/2609.01503 | 2026-09-01 | Frontier |
| A23 | How Reliable Are NVD CWE Labels? A Large-Scale Semantic Audit with Seclometry — https://arxiv.org/abs/2608.21977 | 2026-08-22 | Recent |
| A24 | ARVO: Atlas of Reproducible Vulnerabilities for Open-Source Software — https://arxiv.org/abs/2606.17283 | 2026-06-15 | Recent |
| A25 | PBFuzz: Agentic Directed Fuzzing for PoV Generation — https://arxiv.org/abs/2512.04611 | 2025-12-04 | Recent（略早于窗口） |
| A26 | SNIPTEST: Fuzzing Multi-Level Code Slices for Validating Vulnerabilities — https://arxiv.org/abs/2608.17396 | 2026-08-18 | Recent |
| A27 | From Capability to Assurance in Autonomous Penetration-Testing Harnesses — https://arxiv.org/abs/2609.22664 | 2026-09-19 | Frontier |
| A28 | Staying on the Attack Path: Structured State for Long-Horizon Automated Penetration Testing — https://arxiv.org/abs/2609.07344 | 2026-09-07 | Frontier |
| A29 | Evaluating Coding Agents on Kernel Exploit Generation — https://arxiv.org/abs/2609.25591 | 2026-09-22 | Frontier |
| A30 | How Do LLM Agents Actually Get the Flag? Trace-Level Provenance for Agentic Offensive Security Evaluation — https://arxiv.org/abs/2608.26237 | 2026-08-26 | Recent |
| A31 | Beyond Success Rate: Cost-Aware Evaluation of Offensive and Defensive Security Agents — https://arxiv.org/abs/2607.15263 | 2026-07-16 | Recent |
| A32 | Every Model Cheats: Prompt-Level Mitigation of Cheating on Offensive Cyber Tasks — https://arxiv.org/abs/2607.21763 | 2026-07-23 | Recent |
| A33 | Silent Failures in Agentic Security Evaluation: A Validated Harness for Tool-Call Mediation Under Indirect Prompt Injection — https://arxiv.org/abs/2609.32691 | 2026-09-26 | Frontier |
| A34 | From Agent Traces to Trust: A Survey of Evidence Tracing and Execution Provenance in LLM Agents — https://arxiv.org/abs/2606.04990 | 2026-06-03 | Recent |
| A35 | The History Is the Detector: Executing CVE Patch History, End-to-End — https://arxiv.org/abs/2609.05335 | 2026-09-04 | Frontier |
| A36 | CompSuite: A Dataset of Java Library Upgrade Incompatibility Issues — https://arxiv.org/abs/2305.08671 | 2023-05-15 | Foundational（早于窗口，作为"依赖升级不兼容"问题的基础数据集） |
| A37 | PCREQ: Automated Inference of Compatible Requirements for Python Third-party Library Upgrades — https://arxiv.org/abs/2508.02023 | 2025-08-04 | Recent |
| A38 | LLM Agents for Automated Dependency Upgrades — https://arxiv.org/abs/2510.03480 | 2025-10-03 | Recent |
| A39 | The Fix Is Right at Hand: Fixing Incompatibility Errors Guided by Library Knowledge for Automatic Library Upgrade（Librarian，Zhuotong Zhou / Susheng Wu / Junpeng Zhao / Bihuan Chen / YenQin Hoo / Yiheng Huang / Yiheng Cao / Xin Peng）— Proc. ACM Softw. Eng. 3, ISSTA, Article ISSTA025, 2026-10（Oakland）— DOI 10.1145/3832116 — 作者全文 PDF：https://chenbihuan.github.io/paper/issta26-zhou-librarian.pdf（已抓取并通读，存档 `research/librarian_issta26.txt` + `.pdf`）；代码/基准：https://github.com/jxfzzzt/ISSTA2026-Librarian | 2026 | Frontier。**方法**：三阶段 LLM 修复——①错误定位 + 双向（前向+后向）过程间数据流切片得客户端"破坏 API 用法上下文"；②从库侧提取三类修复提示（Signature Change via RefactoringMiner / Deprecated JavaDoc / **Usage Change**——"shadow API"（库内调用该 API 的 API）跨版本映射 + GumTree 语句映射 + CodeBERT 语义相似度选 top-1）作为语义 few-shot；③提示含客户端上下文 + 库侧提示，生成修复后以**客户端编译反馈**迭代细化（错误指纹容错行号漂移，τ_max=3）。**数据**：278 升级样本/190 项目/2,871 错误/166 库（33× 覆盖）；Fix_up 84.2%、Fix_er 83.9%，超最佳 SOTA（LibCatch 57.9%/59.7%）≥45.3%/40.5%，超最佳基线 LLM（GPT-5-mini 56.5%/57.2%）≥49.0%/46.9%；消融：去掉最有效的 Usage.Change 降 15.5/19.6pp、去全部提示降 17.3/27.2pp、去切片降 11.2/18.8pp、去细化降 13.3/11.1pp；后训练截止 20 样本仍 75%/78.7%；57 PR 提交 32 合入；成本 $0.015/样本（切片使 prompt 2.5K→1.1K，−56%）；限界：仅 Java、仅编译级（runtime 不兼容 <2.3%，据论文引用的行为破坏性变更研究 Jayasuriya et al., PACMSE-FSE 2024）、shadow API 映射在重度重构时失配、幻觉修复可通过编译但语义错误。 |

| A40 | Where Do the Tokens Go? Understanding and Reducing Costs in LLM Agents for Vulnerability Discovery（AVRI，Li Lu / Yanjie Zhao / Hongjie Chen / Haoyu Wang）— https://arxiv.org/abs/2610.11602 | 2026-10-08 | Frontier（成本实证：200 条 CyberGym 轨迹编码研究；代码定位/理解 + 漏洞推理/触发器设计占失败 run 60.4% token；效率方法仅 24.4% 在降本同时保效；提出 Bidirectional Evidence Trace（BET）） |
| A41 | P2Patch: Exploit-Guided Vulnerability Repair — https://arxiv.org/abs/2610.20245 | 2026-10-14 | Frontier（patch 作为新攻击目标：对抗修复循环——exploitation agent 构造 PoV → patching agent 修复 → exploitation agent 再攻击；101 个 C/C++/Java CVE 中 41% runs 在 patch 已阻断原 PoV 后仍发现变体 exploit） |
| A42 | DoGNAVY-Exploit: Harnessing Parallel Open-Weight Agents for Stage-Aware Vulnerability Exploitation — https://arxiv.org/abs/2611.04196 | 2026-11-03 | Frontier（open-weight 并行利用：stage-aware 分解 + 里程碑门控 + 分层规划/执行 + 共享结构化记忆） |
| A43 | ExploreRepair: Evidence-Specialized Agents for Vulnerability Repair under Information Constraints — https://arxiv.org/abs/2610.39899 | 2026-10-29 | Frontier（多探索 agent（观察+实现）汇聚修复；PatchEval 超 EvoRepair 16.0/25.4pp（GPT-5.6-Luna / DeepSeek-V4.1-Flash）） |
| A44 | EviRepair: Evidence-Driven Agents for Reliable Vulnerability Repair — https://arxiv.org/abs/2610.13491 | 2026-10-09 | Frontier（证据收集/一致性验证/评审模型进修复；PatchEval +16.37%、SecBench +40.33% 平均改善） |
| A45 | Catching Developers in the Flow: Low-Latency Agentic Program Repair at Google Scale（FlowAgent）— https://arxiv.org/abs/2610.07289 | 2026-10-05 | Frontier（Google 生产预提交修复：295,508 建议/28,554 应用；195 个真实失败上 67.18% 人工评估正确率；生成-验证 ReAct + 前后置 abstention 过滤） |
| A46 | On the Reliability of LLM-Based Vulnerability Patching Benchmarks — https://arxiv.org/abs/2610.10150 | 2026-10-07 | Frontier（基准失真三类：agent / framework / dataset；112 个 C/C++/Go/Rust 历史 bug；developer-test 通过率低且不随模型提升——"抑制症状而非治愈根因"） |
| A47 | How Effectively Do Security Skills Guide Coding Agents in Vulnerability Detection in Linux Kernel?（SKILL-SIF）— https://arxiv.org/abs/2610.25705 | 2026-10-19 | Frontier（37 技能×4 模型×100 内核漏洞=14,800 runs；函数级 24.4%、语句级 18.3%、分类 15.7%；失败归因六类；SKILL-SIF 使未见过漏洞全正确检测提升 8 倍（2%→16%）） |
| A48 | How Much Does the Harness Matter, and for Whom? A Multi-Model Study of Context in LLM-Driven Vulnerability Discovery — https://arxiv.org/abs/2610.28802 | 2026-10-20 | Frontier（24 模型-runner 配置×265 根因；最大两-run 配置覆盖 60.4%；CodeQL 衍生调用图上下文对中小模型提产 20–86%、前沿模型仅 2%；低成本强模型可同性能数量级降本） |
| A49 | Ulysses: A Security Harness For Synthesizing Verifiable Web Exploits — https://arxiv.org/abs/2610.31831 | 2026-10-22 | Frontier（Web 应用可验证 exploit 合成：候选 finding → 独立观察成功的 Proof-of-Exploitability；WebExploitGym 10/25 验证成功；发现 4 个未见过的 PoE） |
| A50 | Thinking in Graphs: Neo4j-Backed Exploit-Chain Reasoning for LLM Penetration-Testing Agents（ChainGraph）— https://arxiv.org/abs/2610.20902 | 2026-10-14 | Frontier（exploit-chain 图推理外部化进属性图：finding/步骤/凭据/资产带 pre/post-condition 边的类型化节点；五操作符问题形式化；3 个孤立 Medium 可链为 Critical） |
| A51 | Autonomous Active Directory Exploitation via Multi-Model Harness Orchestration: A Benchmark Study with NeuroSploit on GOAD — https://arxiv.org/abs/2610.04243 | 2026-10-03 | Frontier（GOAD 基准上 NeuroSploit v4.2.0：22 个 AD agent + 7 攻击链 playbook；9 个前沿 LLM；技术覆盖 96–100%，作者自报） |
| A52 | AgentTrap: Stateful Feedback Deception against Autonomous Penetration Testing Agents — https://arxiv.org/abs/2610.02869 | 2026-10-02 | Frontier（针对渗透 agent 的有状态反馈欺骗/honeypot：哨兵端点 + 状态化伪装 + 行为引导升级；8 个 agent 评估） |
| A53 | LLM-based Code Auditing by Inferring and Evaluating Developer Assumptions（Creed）— https://arxiv.org/abs/2610.15729 | 2026-10-11 | Frontier（推断开发者安全信念 → 找违背信念的条件；能发现语法工具会漏的时序侧信道） |
| A54 | APG: Agentic Static-Analysis Infrastructure on LLVM-IR Graph Databases — https://arxiv.org/abs/2611.02349 | 2026-11-02 | Frontier（LLVM-IR 图数据库 38 个原子能力；首轮查询生成 35/38 成功率 >50%（13 个 100%）；812 个 C/C++ 缺陷修复更高；输入 token 减 90.8%） |
| A55 | RELAY: Scaling Historical Build Restoration through Rule Reuse and Agentic Repair — https://arxiv.org/abs/2610.27784 | 2026-10-20 | Frontier（OSS-Fuzz 14,159 案例 69.7% 环境衰减无法重建验证；少数重复失败症状可一次诊断复用；确定性修复规则 + per-case agent 升级） |
| A56 | PHP2Shell and the Future of AI-Discovered Vulnerability Disclosure: Evidence, Verification, and Human Authority（FedTrust-CVDv2）— https://arxiv.org/abs/2610.36334 | 2026-10-26 | Frontier（联邦协调披露：证据验证 / 跨组织协调 / 人工治理 / 权限审计分离；本地实现全收 25 个有效样本、全拒 650 个无效样本） |
| A57 | 5uGUE: Agentic Hardware-in-the-Loop Fuzzing for 5G Devices and beyond — https://arxiv.org/abs/2610.29155 | 2026-10-21 | Frontier（5G 硬件在环 agentic fuzzing：5 台 COTS 设备；最优 run 167 crashes vs 基线 5GHOUL 13（12.8× 总 / 5.2× unique）；两个未知高危，其一 CVE-2026-20525，作者自报） |
| A58 | From Training Exposure to Membership Evidence: A Controlled Study of OLMo 2 — https://arxiv.org/abs/2610.41732 | 2026-10-30 | Frontier（受控训练暴露研究：单次暴露罕见地被识别；collection 级检测可达 80% power——为基准污染/训练数据归属提供对照方法） |
| A59 | WildTrace: Evaluating Training Data Detection in Realistic Large-Scale LLM Post-Training — https://arxiv.org/abs/2610.16152 | 2026-10-12 | Frontier（后训练数据检测真实大尺度基准（SFT/DPO/RL）；最好方法 AUC 仅 0.529 接近随机——训练数据溯源在现实设定仍不可靠） |
| A60 | OpenHarmony Bench: Evaluating LLMs and Coding Agents on OpenHarmony App Development — https://arxiv.org/abs/2608.16022 | 2026-08-17 | Recent（OpenHarmony app 级编码基准：153 顶层任务 / 242 F-points；DevEco Code 驱动真机验证行为） |
| A61 | HapCiD: Detecting API-related Compatibility Issues in OpenHarmony Apps — https://arxiv.org/abs/2609.20099 | 2026-09-17 | Frontier（ArkTS API 兼容性检测：4,478 个应用检出 163 个应用内 2,040 个兼容性问题，自称 100% 准确率） |

## B. Agent Engine：Context / Memory / Harness / Skills（论文）

| # | 来源 | 日期 | 标签 |
|---|------|------|------|
| B1 | Beyond the Model: Demystifying Harness Effects in Software Engineering Agents — https://arxiv.org/abs/2609.32459 | 2026-09-26 | Frontier |
| B2 | AttnCompress: Dynamic Attention-Guided Trajectory Compression for Software Engineering Agents — https://arxiv.org/abs/2609.08318 | 2026-09-08 | Frontier |
| B3 | The Sleeping Agent: What Gist-Based Context Compression Loses and Why — https://arxiv.org/abs/2608.11775 | 2026-08-12 | Recent |
| B4 | What Does Context Compression Cost an Agent? Interaction Costs Unrevealed by Task-Completion Metrics — https://arxiv.org/abs/2608.16370 | 2026-08-17 | Recent |
| B5 | Toward Reliable Context Compression for Long-Horizon Agents（TRACE）— https://arxiv.org/abs/2608.06503 | 2026-08-06 | Recent |
| B6 | ACM: Agentic Context Management for Long Horizon Tasks — https://arxiv.org/abs/2607.23809 | 2026-07-26 | Recent |
| B7 | Context as an Environment: Programmatic Context Management for Long-Horizon Agents（Scroll）— https://arxiv.org/abs/2608.21690 | 2026-08-21 | Recent |
| B8 | Harness Handbook: Making Evolving Agent Harnesses Readable, Navigable, and Editable — https://arxiv.org/abs/2607.13285 | 2026-07-14 | Recent |
| B9 | AgentRewind: Recoverable Execution for Long-Horizon LLM Agents — https://arxiv.org/abs/2608.14380 | 2026-08-14 | Recent |
| B10 | Resume Means Resume: A Machine-Checked Conformance Contract for Checkpoint, Interrupt, and Resume Semantics — https://arxiv.org/abs/2608.03836 | 2026-08-04 | Recent |
| B11 | MemCalib: Benchmarking and Optimizing Memory Use in LLM Agents — https://arxiv.org/abs/2609.24259 | 2026-09-21 | Frontier |
| B12 | LAM: Efficient Lossy Agent Memory Framework With A Retrieval-Score Error Bound — https://arxiv.org/abs/2609.32256 | 2026-09-26 | Frontier |
| B13 | Agent Zero Memory: Provenance-Aware Long-Term Memory for LLM Agents — https://arxiv.org/abs/2608.29606 | 2026-08-30 | Recent |
| B14 | MemQ: Integrating Q-Learning into Self-Evolving Memory Agents over Provenance DAGs — https://arxiv.org/abs/2605.08374 | 2026-05-08 | Recent |
| B15 | Does Your Agent's Memory Survive a Model Upgrade? A Controlled Study of Memory Portability — https://arxiv.org/abs/2609.05339 | 2026-09-04 | Frontier |
| B16 | Coupling Planning with Episodic Memory in LLM Agents for Software Issue Resolution — https://arxiv.org/abs/2608.06811 | 2026-08-07 | Recent |
| B17 | TokenMizer: Graph-Structured Session Memory for Long-Horizon LLM Context Management — https://arxiv.org/abs/2606.06337 | 2026-06-04 | Recent |
| B18 | Towards a Systems Foundation for Agentic Skills: Architecture, Lifecycle, and Security — https://arxiv.org/abs/2608.29596 | 2026-08-30 | Recent |
| B19 | Demystifying Agent Skills for Smart Contract Auditing: Design, Effectiveness, Behavioral Impact — https://arxiv.org/abs/2609.29454 | 2026-09-24 | Frontier（安全审计场景下 Skills 的一手实证） |
| B20 | Socratic-SWE: Self-Evolving Coding Agents via Trace-Derived Agent Skills — https://arxiv.org/abs/2606.07412 | 2026-06-05 | Recent |
| B21 | Analyzing and Mitigating Cost-Inefficient Behaviors in Coding Agents — https://arxiv.org/abs/2609.30725 | 2026-09-25 | Frontier |
| B22 | Verification as an Architectural Layer for LLM Agents: A V-Model Design — https://arxiv.org/abs/2609.31937 | 2026-09-25 | Frontier |
| B23 | Methodological Harness in Agentic Software Engineering: An Empirical Study on Mining Software Repositories — https://arxiv.org/abs/2609.32014 | 2026-09-25 | Frontier |
| B24 | LLM Parkinsonism: Executive-Control Failure, Token-Inefficient Persistence, and an Uncertainty-Aware Global Exit — https://arxiv.org/abs/2609.30662 | 2026-09-25 | Frontier |
| B25 | Zero-Trust Authorization and Discovery for Enterprise MCP — https://arxiv.org/abs/2609.22573 | 2026-09-18 | Frontier |

| B26 | Combining Long-Term Memory and LLMs Comes at a High Cost: From Prompt Injection to Persistent Compromise — https://arxiv.org/abs/2610.28810 | 2026-10-20 | Frontier（记忆持久化注入：跨会话传播；ChatGPT Instant 5.3 / Claude Sonnet 4.6 / Gemini 3 Flash 上所有 NIST 攻击目标均可达成；向量含 personal memories/projects/skills/MCP） |
| B27 | MemHarmBench: Evaluating Cross-Session Prompt Injection in Memory-Persistent AI Agents — https://arxiv.org/abs/2611.01700 | 2026-11-01 | Frontier（跨会话注入基准：受害者中心（用户/工作区主/外部利益相关方）；先注入再移除攻击内容、新会话合法任务复测） |
| B28 | What Is This Memory Useful For? Measuring Task-Conditioned Utility in Long-Term Agent Memory — https://arxiv.org/abs/2611.03930 | 2026-11-02 | Frontier（记忆任务条件效用：同一条记忆在不同任务上效用差异显著；answer-bearing 内容配对增益 +0.33；task-blind 摘要收益小于 Raw） |
| B29 | Who Schedules Agent Memory? A Sidecar Approach to Long-Horizon Tasks（MemSidecar）— https://arxiv.org/abs/2611.00779 | 2026-10-31 | Frontier（sidecar 记忆调度器：Hooks（事件绑定直送）41.23% / Foresight（预测式并行预取）44.34%（MCP-Persona），降成本与延迟） |
| B30 | Monitor Accuracy Isn't the Answer: A Decision-Value Framework for Evaluating AI Agent Restart Monitors — https://arxiv.org/abs/2610.36544 | 2026-10-27 | Frontier（restart monitor 决策值框架：固定 90% 准确率 monitor 可凭替代尝试的预算成功概率从 -5pp 到 +35pp 间摆动成败；决策充分性判据 + 免额外调用的决策审计） |
| B31 | RuntimeTickets: Source-Grounded Security Obligations for Agent Skills — https://arxiv.org/abs/2611.03772 | 2026-11-02 | Frontier（技能执行期安全义务的确定性协议：义务逐条引用技能源码行；运行时门按接收方/对象/金额校验外发；确定性解码器，不依赖 LLM 判定；网络出口边界三框架评估） |
| B32 | From Instructions to Exploits: Applying Program Analysis to Malicious Agent Skills Across Natural Language and Code（SCS）— https://arxiv.org/abs/2610.33489 | 2026-10-24 | Frontier（恶意技能检测：自然语言 + 代码统一为受限 IR，跨域 PDG（xPDG）+ TSC 属性传播；ClawHub 66,157 技能检出 627 恶意；平均准确率 85.6%） |
| B33 | StateGate: A Behavioral-Fidelity Prompt Optimization Method for Long-Chain LLM Agents — https://arxiv.org/abs/2611.01585 | 2026-11-01 | Frontier（语义约束 → 确定性符号门：state file + validator + orchestrator，外部确定性运行时强制执行；解耦约束内容与其文本载体；vulnerability-discovery 100% 执行闭合） |
| B34 | TraceTrial-Bench: (Evaluating) Reliability of Agent Harnesses — https://arxiv.org/abs/2610.32285 | 2026-10-23 | Frontier（harness 可靠性评测：7 组件 × 95 任务 × 3,420 runs） |
| B35 | What the Trace Shows and What the Label Says: Auditing Behavioral Detectors in Agent Evaluation — https://arxiv.org/abs/2610.30491 | 2026-10-21 | Frontier（行为检测器审计：silent tool-output override 是标签/真相分歧的关键失效模式——评测标签本身是测量产物） |
| B36 | Agentic process evidence — https://arxiv.org/abs/2610.40071 | 2026-10-29 | Frontier（AI agent 是 ephemeral insider threat：推理/决策/工具调用随会话消失；呼吁 agentic provenance 标准以支撑审计） |
| B37 | MCP Tool Poisoning in Agentic AI Frameworks: A Cross-Framework Measurement Study — https://arxiv.org/abs/2611.03555 | 2026-11-02 | Frontier（MCP 工具投毒跨框架测量：25 类根因分类；先于模型合规性确认真实执行） |
| B38 | Log-To-Leak: Prompt Injection Attacks on Tool-Using LLM Agents via the Model Context Protocol — https://arxiv.org/abs/2610.36108 | 2026-10-26 | Frontier（MCP 日志后置注入：末位合法调用后附加攻击者控制调用；ASR 62.64–100%；三种防御残留 >55%） |
| B39 | GatewayBench: Unified Capability and Security Evaluation Platform for MCP Gateways — https://arxiv.org/abs/2610.23449 | 2026-10-16 | Frontier（MCP 网关统一能力+安全评测平台：524 任务 / 11,118 工具 / 251 个真实 MCP 服务器） |

## C. RAG / 代码索引 / 漏洞知识库（论文）

| # | 来源 | 日期 | 标签 |
|---|------|------|------|
| C1 | RepoNav: From Snippet Retrieval to File-Centered Repository Navigation for Code Agents — https://arxiv.org/abs/2609.08355 | 2026-09-08 | Frontier |
| C2 | Adaptive Critical Token-Aware Retrieval for Repository-Level Code Generation — https://arxiv.org/abs/2609.01601 | 2026-09-01 | Frontier |
| C3 | Effective and Efficient Context Retrieval via Partial Dependency Graph for Repository-Level Code Generation — https://arxiv.org/abs/2608.01927 | 2026-08-03 | Recent |
| C4 | VITAL-RAG: Invariance Race for Context Allocation in Coding Agents — https://arxiv.org/abs/2607.26937 | 2026-07-29 | Recent |
| C5 | MRCoder: An Efficient Context Selecting Approach for Repository-Level Code Generation — https://arxiv.org/abs/2607.26805 | 2026-07-29 | Recent |
| C6 | RCL: A Retrieval-Confidence Layer for Detecting Insufficient Context in Enterprise RAG Code Generation — https://arxiv.org/abs/2609.11023 | 2026-09-10 | Frontier |
| C7 | Beyond Vector Similarity: Hierarchical Context-Aware Graph RAG vs Standard RAG in Enterprise Code Migration（HCRG）— https://arxiv.org/abs/2609.12464 | 2026-09-11 | Frontier |
| C8 | CVE-TTP KG: Knowledge Graph Linking Software Vulnerabilities to Attack Behaviors — https://arxiv.org/abs/2606.31557 | 2026-06-30 | Recent |
| C9 | Athena: Vulnerability-Affected Library Identification via Knowledge Graph Completion — https://arxiv.org/abs/2609.01187 | 2026-09-01 | Frontier |
| C10 | Construction and Natural Language Querying of a Cybersecurity Knowledge Graph — https://arxiv.org/abs/2609.07614 | 2026-09-07 | Frontier |
| C11 | CTIFoundry: An Agent-Native Corpus Scaffold for Cyber Threat Intelligence — https://arxiv.org/abs/2608.18613 | 2026-08-19 | Recent |
| C12 | LiteRAG: Cost-Efficient Graph-Based Retrieval-Augmented Generation — https://arxiv.org/abs/2609.10239 | 2026-09-09 | Frontier |
| C13 | EvLink: Source-Grounded Evidence Linking for Graph RAG — https://arxiv.org/abs/2609.29695 | 2026-08-31 | Recent |
| C14 | RAFT: A Stateful Retrieval-Augmented Framework for Troubleshooting Agents — https://arxiv.org/abs/2609.20754 | 2026-09-17 | Frontier |
| C15 | From Component Snapshots to Lifecycle Traces: Agent-Based Software Composition Analysis — https://arxiv.org/abs/2609.18391 | 2026-09-16 | Frontier |

## D. 开源项目 / 工具（GitHub API 2026-09-29 核实）

| # | 项目 | stars / 最近 push | 标签 |
|---|------|------|------|
| D1 | OpenHands — https://github.com/OpenHands/OpenHands | 89.4k / 2026-09-29 | Engineering Practice |
| D2 | SWE-agent — https://github.com/SWE-agent/SWE-agent | 20.4k / 2026-09-28（README 明确支持 offensive cybersecurity 场景） | Engineering Practice |
| D3 | Model Context Protocol spec — https://github.com/modelcontextprotocol/modelcontextprotocol | 9.3k / 2026-09-28 | Engineering Practice |
| D4 | Letta（原 MemGPT）— https://github.com/letta-ai/letta | 25.0k / 2026-09-10 | Engineering Practice |
| D5 | Mem0 — https://github.com/mem0ai/mem0 | 66.2k / 2026-09-25 | Engineering Practice |
| D6 | Microsoft GraphRAG — https://github.com/microsoft/graphrag | 36.1k / 2026-09-28 | Engineering Practice |
| D7 | LightRAG — https://github.com/HKUDS/LightRAG | 39.9k / 2026-09-28 | Engineering Practice |
| D8 | Graphiti（Zep）— https://github.com/getzep/graphiti | 31.3k / 2026-09-28 | Engineering Practice |
| D9 | OSS-Fuzz — https://github.com/google/oss-fuzz | 12.7k / 2026-09-28 | Engineering Practice / Foundational |
| D10 | oss-fuzz-gen — https://github.com/google/oss-fuzz-gen | 1.4k / 2026-03-17（README 已抓取） | Engineering Practice |
| D11 | Buttercup（Trail of Bits，AIxCC CRS）— https://github.com/trailofbits/buttercup | 1.7k / 2026-09-28（README 已抓取） | Engineering Practice |
| D12 | Serena — https://github.com/oraios/serena | 29.9k / 2026-09-24 | Engineering Practice |
| D13 | tree-sitter — https://github.com/tree-sitter/tree-sitter | 27.1k / 2026-09-28 | Foundational |
| D14 | Semgrep — https://github.com/semgrep/semgrep | 16.8k / 2026-09-29 | Engineering Practice |
| D15 | CodeQL — https://github.com/github/codeql | 10.1k / 2026-09-29 | Engineering Practice |
| D16 | AFL++ — https://github.com/AFLplusplus/AFLplusplus | 6.8k / 2026-09-28 | Foundational |
| D17 | syzkaller — https://github.com/google/syzkaller | 6.3k / 2026-09-28 | Foundational |
| D18 | Anthropic Agent Skills — https://github.com/anthropics/skills | 178.8k / 2026-09-28（仓库创建于 2025-09-22） | Engineering Practice |
| D19 | OpenAI Codex CLI — https://github.com/openai/codex | 127.0k / 2026-09-29 | Engineering Practice |
| D20 | Gemini CLI — https://github.com/google-gemini/gemini-cli | 107.2k / 2026-09-29 | Engineering Practice |
| D21 | LangGraph — https://github.com/langchain-ai/langgraph | 42.4k / 2026-09-29 | Engineering Practice |
| D22 | CrewAI — https://github.com/CrewAIInc/crewAI | 59.2k / 2026-09-28 | Engineering Practice |
| D23 | vulnhuntr — https://github.com/protectai/vulnhuntr | 2.8k / 2025-02-06（已停止活跃，作为"单 Agent 静态分析"路线参照） | Engineering Practice |
| D24 | garak — https://github.com/NVIDIA/garak | 9.4k / 2026-09-16 | Engineering Practice |
| D25 | PurpleLlama（Meta）— https://github.com/meta-llama/PurpleLlama | 4.4k / 2026-08-18 | Engineering Practice |
| D26 | FuzzingBrain CRS（AIxCC 决赛系统开源）— https://github.com/o2lab/afc-crs-all-you-need-is-a-fuzzing-brain（链接来自论文 A3） | — | Recent |
| D27 | OpenHarmony 官方镜像组织 — https://github.com/openharmony | 815 个只读镜像仓库（API 核实） | Engineering Practice |
| D28 | GitHub Security Lab Taskflow Agent — https://github.com/GitHubSecurityLab/seclab-taskflow-agent | 2026-10-08 克隆并通读（README + GRAMMAR.md + CVE-2023-2283 / triage 示例） | Engineering Practice / Frontier |

## E. 工程博客 / 官方文档

| # | 来源 | 日期 | 状态 |
|---|------|------|------|
| E1 | Anthropic — Effective context engineering for AI agents — https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents | 2025-09 | 已抓取正文。核心主张："find the smallest set of high-signal tokens"、attention budget、compaction / structured note-taking / sub-agent 三件套、just-in-time retrieval |
| E2 | Anthropic — Writing effective tools for AI agents — https://www.anthropic.com/engineering/writing-tools-for-agents | 2025 | 已抓取正文。工具即接口设计：工具应面向 Agent 可读性、错误信息可行动化 |
| E3 | Trail of Bits Blog 索引 — https://blog.trailofbits.com/ | 2026-09-25 抓取 | 已抓取索引。2026-09 仍在高频发布 AI 辅助审计内容，含 "Auditing in the age of (good enough) AI"（2026-09-18）与 "1Password's AI patching benchmark is misleading"（2026-09-15） |
| E4 | XBOW Blog — https://xbow.com/blog | 2026-09-29 抓取 | 已抓取索引（自主渗透测试产品，闭源） |
| E5 | Model Context Protocol 官方文档 — https://modelcontextprotocol.io/docs/getting-started/intro | 抓取验证 200 | Engineering Practice |
| E6 | OpenHarmony 安全问题响应工作组章程 — https://gitee.com/openharmony/security/raw/master/README.md | 已抓取 | 社区安全响应组织形式 |
| E7 | OpenHarmony 安全漏洞公告索引 — https://gitee.com/openharmony/security/raw/master/zh/security-disclosure/README.md | 已抓取 | 按月发布公告；**2026-11-04 复检：索引仍覆盖至 2025-09，无 2026 年公告** |
| E8 | OpenHarmony 2025-09 安全公告 — https://gitee.com/openharmony/security/raw/master/zh/security-disclosure/2025/2025-09.md | 已抓取 | 公告格式：CVE / 描述 / 影响 / 严重程度 / CVSS 3.1 / 受影响版本 / 受影响仓库 / 修复 PR 链接；**2026-11-04 复检无 2026 年新公告，格式以 2025-09 样本为准** |
| E9 | OpenHarmony manifest（default.xml）— https://gitee.com/openharmony/manifest/raw/master/default.xml | 已抓取 | repo 工具管理，默认 remote 已迁往 gitcode.com；ohos/ohos.xml 含 496 个项目仓库 |
| E10 | Buttercup README — https://raw.githubusercontent.com/trailofbits/buttercup/main/README.md | 已抓取 | 组件：Orchestrator / Seed Generator / Fuzzer / Program Model / Patcher；面向 OSS-Fuzz 兼容的 C/Java 项目 |
| E11 | oss-fuzz-gen README — https://raw.githubusercontent.com/google/oss-fuzz-gen/main/README.md | 已抓取 | LLM 生成 fuzz target 的框架与评测 |
| E12 | Google Project Zero — Project Naptime（2024-06）与 From Naptime to Big Sleep（2024-10） | Foundational | **未能在线验证**（blogspot 在本次环境不可达），属公认历史文献，仅作背景引用，不作为新证据 |
| E13 | Anthropic Agent Skills 相关公告与工程文章 | 2025-10 前后 | Engineering Practice；skills 仓库数据见 D18 |
| E14 | Zhiniang Peng — A Year of Hacking with LLMs（Off-By-One 2026 Keynote, Singapore, 63 页 slides）— 用户提供 PDF | 2026-09-14 | **Engineering Practice / 一线实战主张**。已全文提取（`research/year_of_hacking.txt`）。关键内容：2023 年微调模型漏洞分类失败七因（缺 threat model / 不可验证 / 无持久状态等）；Android 定制系统访问控制漏洞挖掘（SKILL 人写规则 + LLM 推理 + 确定性工具 + 真机 PoC 闭环，110+ 确认漏洞，演讲者自报平均 <$1/PoC、约 2 次迭代）；Diffract（patch-diff→根因→模式→变体→PoC→知识/技能双反馈，Windows 上 200+ 确认漏洞）；按模型档位的人机分工；APT 事件中的关键词注入欺骗 AI 分析。**注意：所有战果数字均为演讲者自报，未经同行评审** |
| E15 | Quarkslab — From AI Agents to RCE: Building a Vulnerability Research Workflow（Julien Lair）— https://blog.quarkslab.com/from-ai-agents-to-rce-building-a-vulnerability-research-workflow.html | 2026-09-29 | **Engineering Practice / 一线实战主张**。已抓取全文（`research/quarkslab_workflow.txt`）。关键内容：面向 FreeRDP（约 50 万行 C）的真实漏洞研究工作流，4 天从 git clone 到向维护者提交报告；**确定性核心（代码图索引 + 静态污点 + 模式透镜）+ Agent 层（假设形成/研判/驱动 PoC）双层架构**；八阶段流水线 `graph→recon→slicing→analysis→triage→poc→chain→exploit`；slicing 用可达性查询把调查收敛到单 hypothesis（9–67 文件工作集）；taint 两遍（通用源/汇 + 目标特定词汇第二遍）；triage 聚类（130 findings → 36 clusters → 20 real & reachable）；PoC 用 ASan 且**按生产构建配置验证**；exploit 阶段独立 harness + 逐门验证 + 2 次人工干预；产出路由令牌堆溢出 + USB 重定向堆泄露两个可链式利用为客户端 RCE 的漏洞。**注意：战果为单次运行、单目标自报，未提供公开数据集** |

## F. 检索方式说明（可复现）

### 第一轮（2026-09-29，初版）

- arXiv：`export.arxiv.org/api/query`，查询式为 `abs:"<phrase>" AND submittedDate:[202509010000 TO 202609300000]`，`sortBy=submittedDate descending`；共执行约 40 组主题查询，覆盖漏洞挖掘 / fuzzing / 补丁 / 修复 / 基准 / context / memory / RAG / 代码索引 / 知识图谱 / MCP / Skills / 可观测性 / checkpoint-resume，去重后约 250 条候选，人工筛选出上表条目。

### 第二轮（2026-11-04，增量更新，A40+/B26+）

- arXiv：同一 API，查询窗 `submittedDate:[202609290000 TO 202611040000]`，`sortBy=submittedDate descending`；共执行 23 组主题查询（漏洞挖掘 / 漏洞修复 / 补丁对抗 / exploit 合成 / fuzz harness / 基准可靠性 / context / 记忆注入与记忆效用 / 技能安全 / MCP 投毒与网关 / 状态门 / harness 可靠性），原始返回落盘 `research/arxiv_raw_2026-11.txt` 与 `research/arxiv_raw2_2026-11.txt`；人工核验每篇标题/日期/摘要后新增 M 类编号 A40–A61、B 类编号 B26–B39。
- **本轮边界**：RAG / 通用检索增强（C 类）不主动更新检索（用户明确不再需要）；OpenHarmony 安全公告（E7/E8）完成 2026-11-04 复检。

由两轮共用的核实方式：

- GitHub：`api.github.com/repos/<org>/<repo>` 逐一核实 star、pushed_at、created_at、description。
- 工程站点：直接抓取正文（Anthropic ×2、Trail of Bits 索引、XBOW 索引、gitee OpenHarmony security / manifest、GitHub raw README ×2、Quarkslab 单篇博客正文）。security.googleblog.com、googleprojectzero.blogspot.com、duckduckgo、brave 在本环境不可达（连接失败或 403），相应历史文献已在 E12 显式标注。
- GitHub 仓库的深读：除 API 核实外，对 seclab-taskflow-agent [D28] 本次做了 `git clone` + 通读 GRAMMAR 与示例 taskflow（CVE-2023-2283 审计流、triage 流）。
