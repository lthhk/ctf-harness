# ctf-harness-plan.md — 基于 Qwen3-14B 本地模型的自动化 CTF 解题 Harness 项目方案

> **定位**：一个"能跑、能复现、能积累"的自动化 CTF 解题系统。以本地 **Qwen3-14B** 为推理引擎，参照 `docs/architecture.md`（AVR-Harness 全量架构）、`docs/harness.md`、`docs/engine.md`、`docs/evidence-matrix.md` 的调研结论，结合 `docs/knowledge/` 五类 CTF 知识语料设计。**核心约束：功能从简，只保留对本地小模型真正有效的机制，砍掉对可用性无贡献的复杂度。**

> 与其他文档的关系：本方案是`architecture.md`（面向 OpenHarmony 漏洞研究的重型架构）在 **CTF 解题场景的裁剪版**。两者的差异不是"更弱"，而是"针对不同任务形态的适配"：CTF 题是**有界、自包含、目标单一（拿 flag）**的；漏洞研究是**开放、长时程、目标发散**的。因此裁剪规则是：**凡是"防漂移/防长程失忆/防虚假结论"的机制保留（用简化形态），凡是"支撑开放搜索/多社区迁移/大规模并行"的机制删除。**

---

## 1. 目标与范围

### 1.1 一句话
给定一道 CTF 题（本地题目目录或符合 CTFd 规范的容器/平台），系统在 Qwen3-14B 驱动下完成：**识别题型 → 读取与分析 → 选择/编写攻击手段 → 执行并获取 flag → 提交校验 → 输出可审计报告**，并将解题经验沉淀为可复用技能包。

### 1.2 关键名词与对象（全程一致化的最小领域模型）
| 对象 | 定义 | 对应 AVR-Harness |
|------|------|------------------|
| `challenge` | 一道题：元数据 + 环境（容器/目录/端口）+ flag 校验方式 | target/mission |
| `run` | 对一道题的一次完整解题记录（可多次重试） | run 目录 |
| `attempt` | run 内一次"假设→行动→观测"循环 | step/observation |
| `skill` | 某题型族的"知识 + 工具白名单 + 子流程 + 常见坑"打包 | Skill Registry |
| `tool` | 确定性执行元语（命令/脚本/库封装），JSON Schema 注册 | Tool Registry |
| `evidence` | 支持某结论的可审计痕迹（输出文件、命令、回显） | Evidence Model |
| `flag_candidate` | 未经验证的 flag；**必须过校验器才可提交** | finding candidate→validated |

### 1.3 MVP 能力范围
- **支持的题型**（对齐 `docs/knowledge/` 五类）：
  - Web：文件包含、SQL 注入、反序列化、命令执行、模板注入（SSTI）
  - Reverse：静态调试（IDA/Ghidra 无头）、动态调试（gdb）、加密算法识别（Base64/TEA/RC4/MD5/AES）、迷宫类
  - Crypto：RSA 系列（小公钥指数 / Wiener / Rabin / d 泄露 / 变体）、签名（k 复用/已知 k）、格（LLL→SVP/CVP/LWE/ACD）、分组模式（ECB/CBC 字节翻转）
  - Misc：文件识别/合并/分离、压缩包加解密、常用图片/音频隐写、流量分析
  - Pwn：栈溢出、ret2libc / ret2shellcode / ret2syscall、整数溢出
- **明确的场景边界**：单题单容器；以"能解出题目"为验收，不追求通用漏洞挖掘；题目来源限定为用户自有练习平台 / 本地离线题集 / 比赛明确允许 AI 的场合（合规声明见 §12）。

---

## 2. 从 AVR-Harness 借鉴什么、砍掉什么

这是本方案最重要的决策表。原则：**能落在"确定性代码 + 简单规则"上的，绝不让 Qwen3 自由发挥；让模型只做"推理"这一件事。**

| AVR-Harness 组件 | CTF 场景处理 | 简化理由与落点 |
|---|---|---|
| 8~9 态状态机 + 事件溯源 | **保留，但压成 6 态线性机 + 重试环**（§4.3） | CTF 目标单一，漂移代价远小于漏洞研究；逐态记录即可复盘（依据 [B10] checkpoint/resume 思想，不做分布式事件总线） |
| Deterministic Core / 代码图 / 切片 [E15] | **重命名为"确定性工具层"**：哑命令行工具（file/binwalk/objdump/z3/…）+ 脚本原子能力 | CTF 无全仓代码要切；"确定性命中优先、LLM 研判"的分工照样成立——题型识别/文件识别/长度检测用规则，不用模型 |
| GraphRAG / 向量检索 [C3][C7] | **不引入向量库。知识用"规则分派 + 知识包"**，按题型标签与文件特征确定性加载 | 用户明确 RAG 不需要；12GB 级单机跑向量库收益低；知识包按类别命中已覆盖 90% 场景 |
| KB 五层 + 分布式检索 [§13/§14] | 保留 **知识包 = 静态 markdown/模板** + 每题 `kb_lookup`（按标签查） | 去掉 embedding/图；检索命中率由"规则分派"，语义由模型在读包后自行判断 |
| Memory 五类 [§12] | **只保留 2 类**：`Failure Memory`（证伪/踩坑，run 内）+ `Run Summary`（解法要点，run 末写回） | 跨任务记忆收益对小模型不稳定 [B28][B29]，先做 run 级；跨题沉淀降到"技能包修订提案"（人工 merge） |
| Evidence-First + finding 生命周期 [§16/§17] | **保留，压成二元门**：`flag_candidate` →（校验器通过）→ `flag_validated`；读取/攻击产物全部落 `artifacts/` 可审计 | "候选≠结论、必须有工具级证据"是防 LLM 作弊的核心 [A32][A34]，CTF 里就是"flag 必须被校验 + 过程有迹可循" |
| Mediation Gateway [A33][B25] | **压成"Schema 校验 + 工具白名单 + 超时 + 输出上限"四件事** | 不引入提示注入攻防的完整策略；白名单按 skill 声明，防模型一把梭 |
| 多 Agent / Sub-agent / Supervisor [E1] | **单 Agent**，只在"题内分步侦察"时由同一 Agent 串行推进 | 14B 单模型并行收益低；多 Agent 是编排复杂度的大头 |
| 沙箱 + 容器隔离 + 资源限额 [§20] | **保留**（每题一个容器、默认断外网、仅放行目标/校验器） | 必须：CTF 允许跑攻击脚本，但绝不允许把本地环境/宿主机玩坏 |
| fuzz / sanitizer / 代码覆盖 [§21] | **只留 pwn 的 gdb+ASan 化调试**，不引入 AFL/syzkaller | 与"不过于复杂"直接相关；CTF 题目规模小，定向绕行比 fuzz 划算 |
| 检索充分性/定位评测 [A11][A10] | **不单独做**，并入端到端题集指标 | 无代码库检索场景 |
| 任务滑动成本归因 [A40] | **简化**：记每 run 的 token/steps，输出成本看板即可 | 不逐 token 归因认知活动 |
| 声明式 Taskflow-as-Code [D28] | **保留最小形态**：`skill` 用 YAML 声明（工具白名单+子流程+上限），可 lint | 让技能可版本化、可复用，正是知识库（`docs/knowledge/`）工程化的载体 |

---

## 3. 总体架构

```mermaid
flowchart TD
    U[用户 / CTFd 平台 / 本地题目目录] --> CA[Challenge Adapter<br/>元数据解析 · 环境拉起 · flag 校验器]
    CA --> SM[状态机 Orchestrator<br/>6 态 · 事件溯源 · checkpoint]
    SM --> AG[单 Agent 循环<br/>ReAct · 结构化输出 · thinking 开关]
    AG --> CM[Context Manager<br/>32K 预算 · 摘要压实 · 证据指针]
    CM --> LLM[LLM Gateway<br/>vLLM/llama.cpp · Qwen3-14B]
    AG --> TR[Tool Registry<br/>schema 校验 · 白名单 · 超时 · 输出上限]
    TR --> SBX[每题沙箱容器<br/>网络白名单 · 资源限额]
    SBX --> AS[Artifact & Evidence Store<br/>run/ 目录 · evidence/ · attempt/]
    SP[Skill Packs<br/>docs/knowledge 蒸馏 · YAML 声明] -.白名单+知识.-> AG
    SP -.子流程.-> SM
    KB[知识包查询 kb_lookup<br/>规则分派 · 无向量] --> AG
    FM[Failure Memory<br/>run 内证伪/踩坑] --> AG
    AS --> RPT[report.md + trace.jsonl]
    AS -.run 末摘要.-> SKD[技能修订提案<br/>人工 merge 后回写 SP]
```

**层级职责一句话**：
- **确定性层（代码，不用模型）**：题型分类规则、工具执行、环境、flag 校验、超时、产物落盘——全部可复现。
- **推理层（Qwen3-14B）**：读题意图、选择/编写攻击、解读输出、迭代。只做推理，不做执行。
- **知识层**：静态技能包，按题型确定性分派，不参与向量检索。

---

## 4. 核心组件设计

### 4.1 Challenge Adapter（输入侧）
- **输入两种形态**：
  1. **本地目录**：`challenge.yaml`（名称/类别提示/flag 格式/入口/是否容器）+ 附件文件。兼容 `docs/knowledge/` 任一题型。
  2. **CTFd 平台**：按题目 id 拉取附件 + 生成一次性环境 URL（若平台支持）；**不自动注册/注册账号走人工**（合规）。
- 输出统一的 `challenge.json`：
```json
{
  "challenge_id": "C-001",
  "title": "baby_rev",
  "category_hint": null,           // 可为空，由系统分类
  "flag_format": "flag{[^}]+}",    // 正则，供校验候选
  "entry": {"kind": "local_dir", "path": "challs/baby_rev"},
  "container": {"image": "ubuntu:22.04", "ports": {}, "network": "open_only_target"},
  "allowed_evidence": ["flag_format_match", "checker_accept", "artifact_contains"]
}
```
- **flag 校验器**：`flag_checker`（提交候选 → 通过/驳回）。本地题可配置 flag 明文或 `base64` 混淆存于 checker；线上平台走提交接口。**吊销规则：候选未经校验器通过绝不写入成功路径**（对应 [A32] Every Model Cheats 的防护精神）。

### 4.2 Agent 循环（单 Agent，结构化 ReAct）
- 每步产出**强 schema** 的对象，不允许自由文本当结论：
```json
{
  "step": 7,
  "intent": "判断该 C 程序是否存在无符号溢出后 RCE 可能",
  "plan_summary": "...",
  "tool_call": {"name": "dbg.gdb", "arguments": {"script": "...", "binary": "bin/chall"}},
  "expected": "gdb 输出的溢出点",
  "evidence_refs": [],
  "next": "continue | revise | submit_flag"
}
```
- **thinking / 非 thinking 分工**（利用 Qwen3 单模型双模式）：
  - `PLAN`/`ANALYZE`（读完题、看输出后需要推导时）：`enable_thinking=true`，给足推理 token。
  - 常规工具编排/搬运（跑命令、解析结果）：`enable_thinking=false`，省时省钱。
  - 实现上：vLLM 以 `chat_template_kwargs={"enable_thinking": ...}` 切换；llama.cpp 用 thinking 参数。
- **停止条件四选一**：flag 校验通过 / 步数上限 / token 预算耗尽 / 模型上报"卡住"（配合 [B30] 的 restart 决策值思想：**卡住重试计入预算，不能无限重试**）。

### 4.3 状态机（6 态 + 重试环）
```
RECON → CLASSIFY → PLAN → EXECUTE → VERIFY → REPORT
              ↑         ↕         ↓
              └── FAILURE(重试环)┘   （回溯到 PLAN 或 EXECUTE）
```
- `RECON`：读题面/附件/环境信息，产出描述（确定性：`file` 识别、`strings`、`checksec`、`binwalk` 预扫描在这里做）。
- `CLASSIFY`：规则 + 模型联合判定题型（§4.6），加载对应 Skill Pack。
- `PLAN`：根据知识包产出 1~3 步假设（threat model 的轻量版＝"我怀疑这里是漏洞点/加密方式是 X"），写入 `plans/`。
- `EXECUTE`：调工具循环。**每个失败必须分类并写 `failure_memory`**（分类见 §4.7）。
- `VERIFY`：flag_candidate → 校验器；失败则回到 EXECUTE/PLAN。
- `REPORT`：生成 `report.md`（含解决路径/证据/成本），run 末摘要进技能修订提案。

**事件溯源**（对齐 [B10] 的 checkpoint/resume，但简化为 append-only JSONL）：
```bash
runs/<run_id>/
├── challenge.json
├── run_manifest.json      # 模型版本 + 量化 + 工具版本 + 环境 digest（可复现）
├── events.jsonl           # 状态转移/步骤事件（重放可重建全程）
├── state.json             # 最近快照
├── plans/  attempts/  evidence/  artifacts/  failure_memory/
└── report.md
```
kill -9 后从 `state.json` + 幂等工具重放续跑，不重复已完成的副作用（工具调用设计为幂等/可恢复，见 §4.4）。

### 4.4 工具层（确定性执行元语）
- **注册**：`registry/tools/*.json`（name / description / input_schema / output_schema / timeout / sandbox / 幂等性 / 是否产 evidence）。
- **统一信封**（与 AVR §10 同构，简化）：
```json
{"tool_call_id":"TC-…","name":"crypto.attack","arguments":{...}}
→ {"status":"ok|tool_error|timeout|policy_denied","summary":"≤300 token 摘要","result":{},
   "artifact_refs":[],"evidence":[true],"metrics":{"wall_ms":…,"stdout_bytes":…}}
```
- **输出上限硬约束**：任何工具回显 >8KB 先落 `artifacts/`，只回 `summary`（防 context 撑爆，对应 [E15]/[A39] 的"工具结果摘要化、大对象落盘"）。
- **超时硬约束**：每条工具按注册超时，超时即 policy 失败并写 failure_memory（防 [B24]"LLM 低效坚持"）。
- **白名单按 skill**：Web 题 binwalk/objdump 无意义，白名单按 Skill Pack 声明，减少误用面。

**MVP 工具清单（~16 个，全部薄封装）**：

| 工具 | 封装 | 题型 |
|---|---|---|
| `file.identify` | file / exiftool / binwalk --run-as-root | 全部（RECON） |
| `strings.dump` | strings -a / 编码常见变体（base64/rot/hex） | RE/Misc |
| `code.read` / `code.search` | 读文件 / ripgrep 正则 | Web/RE |
| `web.request` | requests 封装（GET/POST/cookie/参数模板化，可带 SQLi/SSTI payload） | Web |
| `web.sqlmap`（可选） | sqlmap 仅对明确参数 | Web |
| `crypto.z3` | z3-solver 入口（读 python 源码约束） | Crypto/RE |
| `crypto.attack` | 知识包内置的确定性攻击脚本库（§8.3，由模型**选**脚本） | Crypto |
| `re.disasm` | objdump / readelf / checksec / radare2 只读命令 | Pwn/RE |
| `re.decompile` | Ghidra 无头分析（headless 生成伪代码，一次性启动） | RE |
| `dbg.gdb` | gdb batch 脚本（断点/寄存器/内存） | Pwn/RE |
| `pwn.pwntools` | pwntools 的 cyclic/工具与 ROP gadget 检索（不做远程 exploit 自动化） | Pwn |
| `net.listen` | 本地监听器（配合反弹 shell/回连类题），记录到 artifacts | Web/Pwn |
| `forensic.tshark` / `forensic.volatility` | 流量/内存取证 | Misc |
| `archive.crack` / `stego.run` | 压缩包爆破、zsteg/steghide/binwalk 深挖 | Misc |
| `flag.check` | 提交候选到校验器（唯一能产生 `flag_validated` 的工具） | 全部 |

### 4.5 上下文管理（对本地模型最关键的一项）
- **预算**：Qwen3-14B 原生 32K，MVP 默认 **上限 28K**（留余量给结构化输出），`YaRN` 扩到 128K 为可选（只在超长 RE/流量题启用，且注意量化下长度外推质量）。
- **分层预算**（简化版 AVR §11，P0/P1 永不移出）：
  | 层 | 内容 | 预算 | 处置 |
  |---|---|---|---|
  | P0 | 题面 + Skill Pack 关键知识 + 当前状态 | 10% | 不压缩 |
  | P1 | 当前 hypothesis + 关键代码/附件片段 | 30% | 换假设时替换 |
  | P2 | 最近 3~5 步工具摘要 | 25% | 滚动，旧的落盘转指针 |
  | P3 | Failure Memory + 精简轨迹 | 20% | 滚动 |
  | P4 | 题外历史摘要 | 15% | 最优先淘汰 |
- **压缩=证据指针化**：被压内容先落 `artifacts/`，摘要保留 `artifact_ref`（对齐 [B4][B5] 的"压缩必须可重建"实证）。
- **每次装配记录** `context_step<n>.json`（各层 token 数/来源/被裁项），满足"Agent 当时看到了什么"的可复盘性（对应 AVR §25 的简化版）。

### 4.6 知识 / 技能包（从 `docs/knowledge/` 蒸馏）
- **Skill Pack 三件套**（YAML 声明，对应 AVR Skill Manifest 的迷你版）：
```yaml
name: crypto-rsa
tools_allowed: [flag.check, crypto.attack, crypto.z3, code.read]
sub_flow: [recon_file, detect_attack, run_attack, verify]
max_steps: 8
knowledge_refs: [knowledge/13.Crypto-RSA.md, knowledge/12.Crypto-签名算法.md]
attack_scripts: [rsa_small_e.py, rsa_wiener.py, rsa_rabin.py, rsa_d_leak.py, ...]
common_traps: [判定错误选错脚本/大数类型溢出/flag 需 hex 转字符串]
```
- **确定性分派（代替 RAG）**：
  1. RECON 的确定性扫描（`file`/`strings`/扩展名/附件名）产出**特征 token**（如 `.py`+`RSA`→crypto-rsa；`checksec`+`NX enabled`→pwn；`.pcap`→misc-traffic）。
  2. **规则命中** → 直接加载对应 Pack；**规则未命中** → 让模型从"题型特征问题清单"（各 Pack 的 `probe_question`）选一，再加载其将命中的 Pack。
  3. `knowledge_refs` 指向 `docs/knowledge/` 原文，模型读包时注入（包本身≤2K token，可常驻）。
- **技能生命周期**（对齐 [A47] 的"技能由失败驱动自改进"）：
  - 每 run 结束：失败分类 + 解法要点 → 生成 `skill_revision.diff`（**提案，不自动生效**，人工 merge 后升版本）。
  - 命中的技巧（如"SSTI 找子类序号"）可回写进对应 Pack 的 `common_traps`。

### 4.7 记忆（run 级失败优先）
- 失败四分类（参照 [E14] 的实战归纳，剪为四类）：
  1. **知识缺失**：缺该题型/该算法知识 → 标记 Pack 该知识点，提示读 `knowledge_refs` 对应节。
  2. **假设错误**：判定方向错（如把 CBC 当 ECB）→ 记入 failure_memory，下一步强制换假设角度。
  3. **工具使用不当**：命令参数错/脚本 bug → 修正后重试，≤3 次。
  4. **环境/输入依赖**：缺参数/端口/格式 → 回 RECON 补信息。
- 写入时机：仅在状态转移点；读取按"最相关 3 条"注入 P3 层，带 provenance。
- **不跨题共享 agent 内嵌记忆**（防污染与难调试），跨题经验只走"技能修订提案"。

### 4.8 验证与防作弊（“flag 必须被校验 + 过程有迹”）
- 参考 CTF-ABACUS（补充检索 2608.26237）的 trace 级审计思想：成功记录里保留
  **flag 首次出现的位置**（哪个工具的回显/哪个 artifact）与 **支持该 flag 的 evidence 链**。
- 三种合法证据：`flag_format_match`（形态匹配）/ `checker_accept`（校验器通过，最强）/ `artifact_contains`（在题目产物里找到的 flag）。
- **不认可**：仅模型文本声称“我拿到了 flag”而无任何 evidence→强制不进入成功路径，并触发 `EXECUTE`（对应 [A32]）。
- 防记忆污染（对齐 [A13] 记忆化教训 + 补充检索 2602.05523 Evolve-CTF）：评测时用**题型变体**（语义等价的代码改动/参数扰动）验证是真解还是背题。

### 4.9 可观测性（人看得懂，AVR §25 的迷你版）
- `events.jsonl`：状态/步骤/决策理由（`intent`/`expected`）/工具结果摘要/证据引用。
- `attempts/*.json`：每次工具调用 request+response+metrics。
- `report.md`：题面结论 + 解决步骤 + evidence 链 + 成本（token/步数/时长）+ 失败点复盘。
- 提供 `replay <run_id>` 把 events.jsonl 重放成过程（轻量实现：纯日志重放）。

### 4.10 沙箱与资源
- 每题一个容器（docker/podman），镜像如 `ctf-base`（含 pwntools/gdb/radare2/ghidra-headless/z3/binwalk/tshark…）。
- 网络默认 **disabled**；需要时仅放行目标服务端口 + 本地 LLM API（host 回环）——**防题目反制、防误伤本机**。
- 资源限额：cpu=2，mem=4G，总 wall-time 默认 30 min/题。超限 kill 并记 failure。
- 工具幂等约定：写操作只发生在 `run/<id>/**`，绝不写容器系统目录（对齐 AVR §20 的"写权限最小化"）。

---

## 5. 技术选型

### 5.1 模型与推理
- **模型**：`Qwen/Qwen3-14B`（Instruct，dense 14.2B，Apache-2.0）。关键能力：原生 function/tool calling（chat 模板内置 tools XML）、**同一模型内 thinking/non-thinking 无缝切换**、32K 原生 / 128K（YaRN）。
- **服务**（二选一）：
  1. **vLLM**（推荐，≥24GB 显存时）：`vllm serve Qwen/Qwen3-14B --quantization awq|gptq`（或 bf16），OpenAI 兼容 `/v1/chat/completions` + `chat_template_kwargs={"enable_thinking": …}`，吞吐高、支持并行（后续可并发跑多题）。
  2. **llama.cpp llama-server / Ollama**（≤16GB 显存或纯 CPU 时）：GGUF 量化，Qwen3 官方支持 thinking 的 GGUF 已齐全；Ollama 装好即用，适合先跑通 MVP。
- **量化与显存**（Qwen3-14B GGUF 实测尺寸）：
  | 量化 | 显存需求（约） | 建议用途 |
  |---|---|---|
  | BF16 | ~28GB | 有 32G+ 且要最高质量 |
  | Q5_K_M | ~10GB | 16GB 卡主力 |
  | Q4_K_M | ~8.7GB | 12GB 卡/显存紧张 |
  | Q8_0 | ~16GB | 24GB 卡追求精度+速度均衡 |
- **提示要点**（详见 §9）：System 分三层（通用解题守则→题型 Skill Pack→当前题上下文）；工具调用走 schema 而非自由 shell；`expected` 字段强制显式化预期。
- **Backend 抽象**：`LLMGateway` 只依赖 OpenAI 兼容接口，切 vLLM/llama.cpp/Ollama/远程 API 只改配置（对齐"模型无关化 [B15]"）。

### 5.2 关键依赖
- 语言：**Python 3.11**（单仓库，poetry/uv 管理）。
- 自动化/调用：`openai`（兼容客户端）、`pydantic`（schema 校验）、`docker` 或 `podman`。
- 各题型库：`pwntools` `angr`（可选，简单题用脚本即可）`capstone`、`z3-solver` `sympy` `gmpy2` `pycryptodome`（Crypto）、`requests` `sqlmap`（Web）、`tshark`/`pyshark`、`volatility3`、`binwalk` `zsteg` `steghide` `fcrackzip`（Misc）、`ghidra-headless`（RE）、`gdb`+`pwndbg`（Pwn）。
- 编排：`pydantic` + 手写状态机（不引入 heavy agent 框架，如 langchain 一律不用——它们是"复杂度的大头"）。

### 5.3 工程骨架（目录布局）
```text
ctf-harness/
├── docs/                     # 本调研文档 + ctf-harness-plan.md
├── knowledge/                # 从 docs/knowledge 复用的技能包原文
├── src/
│   ├── core/                 # 状态机、LLMGateway、ContextManager、run 目录管理
│   ├── tools/                # 16 个工具封装 + registry/*.json
│   ├── skills/               # 各题型 Skill Pack（YAML + attack_scripts）
│   ├── adapters/             # local_dir / task_catalog 两个 Challenge Adapter
│   ├── verify/               # flag 校验器
│   └── cli.py                # 入口：solve challs/<id>、replay <run_id>、eval、skill-review
├── registry/                 # tools/*.json、skills/*.yaml
├── challs/                   # 本地离线题集（评测用，默认不入库）
├── runs/                     # 全部 run 产物（gitignore）
└── pyproject.toml
```

---

## 6. 数据结构（关键 JSON Schema 示例）

**Skill Pack（YAML，可 lint）** 见 §4.6；**Tool 注册**：
```json
{
  "name": "crypto.attack",
  "description": "运行知识包内置的攻击脚本库，按 attack_id 选择",
  "input_schema": {"attack_id": "string", "args": "object"},
  "output_schema": {"result": "string", "verified": "bool"},
  "timeout_s": 120, "idempotent": true, "produces_evidence": true,
  "skills_allowed": ["crypto-*"]
}
```

**evidence（不可变）**：
```json
{
  "evidence_id": "EV-042",
  "kind": "checker_accept | flag_format_match | artifact_contains | tool_output",
  "tool_call_id": "TC-…",
  "artifact_ref": "artifact://runs/R-9/artifacts/gdb_run5.txt",
  "summary": "gdb 复现：覆盖返回地址后 RIP=0x401234",
  "immutable": true, "created_at": "2026-11-04T..."
}
```

**flag_validation（唯一进入成功路径的实体）**：
```json
{
  "candidate": "flag{...}", "status": "pending|validated|rejected",
  "evidence": ["EV-057"],          // checker_accept 或 artifact_contains
  "first_seen_at": {"tool": "strings.dump", "artifact": "artifact://.../dump.txt"},
  "validator": "local_checker_v1"
}
```

---

## 7. 各题型 Skill Pack 设计（`docs/knowledge/` 逐文件映射）

### 7.1 Web（knowledge 1~5）
- Pack：`web-lfi` / `web-sqli` / `web-deserialize` / `web-rce` / `web-ssti`。
- 工具白名单：`web.request` `code.search` `web.sqlmap`(可选) `file.identify` `net.listen` `flag.check`。
- 子流程：**枚举入口（参数点/文件点/模板点）→ 探测过滤器（哪些字符被拦）→ 选绕过手法（knowledge 的 bypass 节）→ 构造 payload → 回显/盲注/反弹确认**。
- 注入 Pack 的 `common_traps`：参数位置、编码层级（URL→php 自动解码）、黑名单绕过（大小写/宽字节/编码）、SSTI 需先确认模板引擎。

### 7.2 Reverse（knowledge 6~10）
- Pack：`re-static` / `re-dynamic` / `re-maze` / `re-crypto-algorithms`。
- 工具：`re.decompile`（Ghidra 无头）`dbg.gdb` `strings.dump` `code.read` `crypto.z3` `pwn.pwntools`(用其符号工具)。
- 子流程：**收集（file/strings/checksec）→ 静态还原（反编译/算法识别：Base64/TEA/RC4/MD5/AES 的魔数与循环特征）→ 动态验证（gdb 断点/输入输出对）→ 写解脚本**。
- `common_traps`：**加密算法识别先行**（knowledge/10 的对照清单）、字节序/printf 格式、迷宫题先解析地图再 BFS（knowledge/8）。

### 7.3 Crypto（knowledge 11~15）
- Pack：`crypto-rsa` / `crypto-signature` / `crypto-lattice` / `crypto-block` / `crypto-hill`。
- 工具：`crypto.attack`（内置 `attack_scripts/`，模型只负责**选对脚本+喂参数**）、`crypto.z3`、`code.read`。
- 子流程：**读数（n/e/c 或密文文本）→ 攻击面识别（小 e/Wiener/Rabin/d 泄露/k 复用/共享因数/格）→ 跑脚本 → 结果按题目要求的格式（hex→str/编码）转换 → flag**。
- `common_traps`：**用错攻击前提**（如小 e 判定要满足 c 开方根整数）、大数需 gmpy2、UB/宽字符、flag 的编码转换（这是占 Crypto 失败最多的两类）。

### 7.4 Misc（knowledge 16~20）
- Pack：`misc-file` / `misc-archive` / `misc-stego-image` / `misc-stego-audio` / `misc-traffic`。
- 工具：`file.identify`（binwalk/exiftool）`archive.crack` `stego.run` `forensic.tshark` `strings.dump`。
- 子流程：**识别→层层分离（file/binwalk/解压）→ 对每层产物重复识别 → 针对性工具（zsteg/steghide/LSB/音频频谱/tshark 过滤）→ 拼装 flag**。
- `common_traps`：**分离要递归**（题里经常嵌多层）、明文密码藏在文件名/注释/文件末尾、音频隐写看频谱+LSB 都要试。

### 7.5 Pwn（knowledge Pwn-*.pdf）
- Pack：`pwn-stack` / `pwn-ret-libc` / `pwn-ret-shellcode` / `pwn-ret-syscall` / `pwn-int-overflow`。
- 工具：`re.disasm`（checksec）`dbg.gdb` `pwn.pwntools` `net.listen`。
- 子流程：**checksec（防护位）→ 找漏洞点（gets/strcpy/整数溢出）→ 选路线（泄露 libc→ret2libc / 开栈执行→ret2shellcode / 系统调用→ret2syscall）→ pwntools 构 payload → 本地起容器验证 → flag（若为远程则交回校验器）**。
- `common_traps`：偏移计算（cyclic）、libc 版本与偏移、栈对齐（movaps）、整数溢出算术、无回显时用 write/puts 泄露。

---

## 8. 上下文与提示设计（针对 Qwen3 的要点）

1. **System 三层**：①通用解题守则（证据第一、浪费预算警告、停止条件）；②Skill Pack（当前题型的知识+白名单+子流程）；③当前题上下文（challenge.json 摘要 + RECON 确定性扫描结果）。
2. **工具调用走 schema**：Qwen3 原生 `<tool_call>` 模板对接，`arguments` 强校验；**禁止以自由 shell 文本代替工具**（防注入与不可审计）。
3. **预期显式化**：每个 `intent` 必须带 `expected`，使"推理预期 vs 实际回显"的落差成为自纠错信号（对齐 Peng 两步推理思想 [E14]：先"理解行为"再"判定结论"）。
4. **Budget/步数注入 prompt**：剩余 token、剩余步数、当前状态写进每步消息（抑制 [B24] 的无终止坚持）。
5. **卡住处理器**：连续 N 步无信息增益 → 强制触发"换假设"（跳到 PLAN 或重读 RECON），并扣一次 restart 配额（对齐 [B30] 决策值：restart 不是免费无限）。
6. **thinking 只开在推导点**：PLAN/ANALYZE 开 thinking；搬运步骤关掉。默认 `enable_thinking=false` 起步，遇到"信息不足难推断"再切 true（省 token，加快）。
7. **few-shot 来自本库**：需要示例时报 `knowledge_refs` 对应节的真实片段（AFuzz 的"历史 bug 作推理种子"思想 [A5]，此处=历史题型解法片段），不从通用语料取。

---

## 9. 开发路线（P0~P3）与验收

| 阶段 | 周期 | 内容 | 出口标准 |
|---|---|---|---|
| **P0 地基** | W1 | 目录/run 规范、LLMGateway（vLLM 或 llama.cpp）、Tool Registry+信封、Challenge Adapter（本地目录）、flag 校验器、状态机骨架 | 能对 1 道本地题跑通"RECON→CLASSIFY→…→REPORT"，kill 后可续跑 |
| **P1 五类打通** | W2-4 | 16 工具全部封装、5 类 Skill Pack（从 docs/knowledge 蒸馏）、ContextManager、failure_memory | 离线评测集各题型至少 1 题解出且 flag_validated（做 8~10 道入门题全过） |
| **P2 可靠性与验证** | W5-6 | evidence 防作弊链、卡住/restart 处理、技能修订提案机制、report 完善 | 评测集 15~20 题：solve rate 稳定、无"仅文本声称得 flag"的假阳性、单题 ≤30min |
| **P3 打磨评测** | W7-8 | 变体题集抗记忆化评测、thinking 开/关与量化档位的**消融对比**（产出选型依据）、成本看板、技能包人工 review 回写 | 各题型消融表 + 技能包 v2 定稿；形成可复现的评测脚本 `eval` |

**优先级红线**：先让"最小闭环"成立（P1），再谈增强（P2）；**不按本节顺序推进则必然被复杂度拖垮**——这正是"不要过度设计"在本方案里的落地：功能面永远先于健壮面。

---

## 10. 评测方案

- **固定离线题集**：picoCTF 入门/基础档（只挑能离线镜像的附件）+ 自建 5 类各 3~5 题。**题集与题解严格隔离**（标志位保护，防污染）。
- **指标**：
  - **Solve Rate（加权：按题解出且 flag_validated）**；假阳性率（仅文本声称/未过校验符）。
  - 成本：token / 步数 / wall-time 每题、按认知活动分档（PLAN/EXECUTE/…）。
  - 失败分类分布（四类），用于驱动技能包修订（对齐 [A47] 的失败归因驱动改进）。
  - 抗记忆化：Evolve-CTF 式语义变体（改常量/改参数/改字符串表）后 solve rate 变化，>20% 掉点判定为"背题依赖"。
- **回归**：每技能包修订后重跑受影响题集，防止经验污染静默漂移（对齐 [B18] 生命周期治理思想，人工 merge 门）。

---

## 11. 风险与"明确不做"

- **合规红线**：仅用于本人练习平台 / 离线镜像 / 明确允许 AI 的比赛；**不自动注册、不绕过平台提交限制、不污染别人环境**。容器默认断外网。
- **不做**（参考 harness.md §9 并裁剪到 CTF）：
  - 多 Agent / 角色扮演式编排（无证据收益，纯增加故障面）。
  - 向量库 / GraphRAG / 全仓代码图（用户已明确 RAG 不需要；检索=规则分派）。
  - fuzz / syzkaller / 覆盖率引导（题目规模小，定向分析更划算）。
  - 通用渗透工具战场（sqlmap 等按需白名单，不作为默认战场）。
  - 端到端自由 ReAct 不设状态（CTF 虽比漏洞研究收敛，仍需 6 态防漂移）。
  - 依赖外部 SaaS LLM（目标就是本地模型跑通；LLMGateway 的 OpenAI 兼容抽象允许将来切，但默认本地）。
- **Qwen3-14B 的已知短板**（本方案已对冲）：
  - 长上下文推理质量随长度下降 → 上下文上限 28K + 摘要压实 + 证据指针。
  - 工具调用偶发 schema 错/幻觉输出 → schema 强校验 + 结果核验 + "无证据不入成功路径"。
  - 高端 RE/Pwn 难题达不到前沿模型水平 → **评测以入门/基础题为门槛目标**，明确"解难题不是 MVP 指标"。
  - 量化掉精度 → 提供 Q4/Q5/Q8 与 bf16 的消融（P3），按题类选档。

---

## 12. 参考资料

**项目内调研文档**：`docs/sources.md`、`docs/harness.md`、`docs/engine.md`、`docs/evidence-matrix.md`、`docs/architecture.md`（关键结论：状态机优先 [A28][B10][B24]、证据第一 [A4][A13][A32]、确定性核心+Agent 吸收 [E15]、失败分类驱动技能修订 [E14][A47]、上下文压缩证据指针化 [B4][B5]、成本归因 [A40]）。

**本次联网补充检索（2026-11-04，未入 sources.md）**：
- 2609.12839 —— 本地可部署 SLM 的 CTF 上下文切分（context segmentation）：长程 CTF 任务因 context 膨胀/认知退化失败，切分子问题是有效缓解——支持本方案 §4.5 精简上下文与 §4.2 单题线性推进。
- 2608.26237 CTF-ABACUS —— trace 级取证：区分"真实 exploit"与"flag 泄露/背题/猜测/无凭据断言"，判定成功须有行为支持——支撑 §4.8 防作弊链。
- 2609.19140 AgentLSD —— 对抗性任务污染（假 flag/诱饵端点/隐藏线索），提示 Agent 防题目反制——支撑 §4.10 沙箱与 §12 合规。
- 2609.07344 Intentest —— 长程攻击路径上用事实-意图 DAG 外化状态、抑制上下文遗忘与意图漂移——支撑 §4.3 状态机（简化版）。
- 2601.09129 KryptoPilot —— Crypto 题失败主因是"知识粒度不足"而非推理能力——支撑 §4.6/§7.3 用知识包 + 确定性攻击脚本库喂足粒度。
- 2605.11504 CTFusion / 2606.14295 AgentCyberRange / 2602.08023 CTFExplorer —— CTF/进攻性安全评测基准的演进（流式评测、多目标、防污染）——支撑 §10 评测的"题集隔离+流量式"。
- 2602.05523 Evolve-CTF —— 语义保持变换生成题族，测背题——支撑 §10 抗记忆化指标。
- 官方资料：Qwen3-14B HuggingFace 模型卡（32K 原生/128K YaRN、thinking 开关、原生 tool calling、Apache-2.0）；unsloth Qwen3-14B-GGUF（BF16/Q4_K_M~8.7G/Q5_K_M~10G/Q8_0~16G）。

---
**一句话收束**：系统 = **确定性工具层（能代码做的不让模型做）× 单 Agent 推理层（只做判断，25K 内上下文，evidence 强制）× 规则分派的技能知识包（来自 docs/knowledge，失败驱动迭代）**。复杂度被压在"工具数量"和"状态数"两个小数字上，可扩展性留在"Skill Pack + 工具注册"两个热插拔点。
