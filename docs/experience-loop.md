# 自动经验沉淀闭环

一次解题结束后，轨迹不只是日志：可复用的部分会被提炼成场景级经验，经独立题目验证、
归纳和提升后，在下一次解题时自动注入，并根据后续运行结果持续修正。

唯一目标是**让后续解题更有效**；因此整条链路只信任可观察事实：真实运行终态、校验器结论、
独立题目支持度，以及实际注入后的成功/失败反馈。

## 1. 完整闭环

| 阶段 | 触发 | 产物 | 关键约束 |
| --- | --- | --- | --- |
| 轨迹提取 | 终态真实自主运行 | `Trajectory` 内存对象 | 成功只认 `SUCCEEDED + VERIFIED`；Mock 与人工辅助运行不入库 |
| 反思（propose） | 后台自动执行，或 `experience sync/reflect` 补跑 | 候选池 `indexes/experience_candidates/lessons.jsonl` | 递归脱敏、作用域闸门、按运行指纹幂等 |
| 归纳（consolidate） | 手动或配置开启 | 合并同类措辞的 consolidated 候选 | 模型只提议分组，本地重新验证作用域与成员相关性 |
| 提升（promote） | 自动反思/`experience promote`/`experience cleanup` | `knowledge/<类别>/lessons-<场景>.md` | 至少 2 个不同 `challenge_id` 支持，且达到置信度阈值 |
| 注入 | 解题 prepare 与关键观察之后 | 状态上下文中的 `[参考资料 ...]` 消息 + `experience.injected` 事件 | 每 run 最多 3 条，同 run 不重复，补充检索最多 4 次 |
| 反馈 | 后续 run 终态 | 候选的 `usage_count/success_count/failure_count/review_status` | 每 run 只记一次；只有 `VERIFIED` 算成功 |

### 自动反思

真实模型（`execution_origin=real_model`）且自主执行（`interaction=autonomous`）的 run 到达
终态后，`RunService._execute()` 的 `finally` 会在后台线程调用
`evolution/auto_reflect.py`：

1. 重新打开独立 SQLite 连接，读取已提交的终态；
2. 提取轨迹并提炼候选；
3. 记录本 run 命中经验的反馈；
4. 提升达标候选并重建经验文件。

反思使用独立连接且后台运行，慢、超时或模型异常都不会修改已经提交的解题结果；异常写入
`indexes/experience_candidates/auto_reflect_errors.jsonl`。进程退出时未跑完的后台反思，
可用 `ctf-harness experience sync` 按运行指纹补跑；已处理且指纹未变化的 run 不会重复
调用模型。

## 2. 一条经验是什么

定义在 `evolution/lesson.py`：

| 字段 | 含义 | 要求 |
| --- | --- | --- |
| `lesson_id` | 稳定 ID | `L-` + 12 位十六进制内容摘要 |
| `scene` | 场景类 | 取自 skill 注册表（`web-sqli`/`web-lfi`/`crypto-rsa`/…），外加 `workflow` |
| `type` | `technique` / `pitfall` / `verification` / `workflow` | 枚举 |
| `cue` | 可观察线索 | 状态码、响应头、参数、文件名、报错文本等可辨认信号 |
| `lesson` | 从线索推出的结论 | 不得是空话，不得包含本题身份信息 |
| `next_step` | 具体下一步 | 含工具名、HTTP 动词、载荷或可执行操作 |
| `challenges` | 独立支持度来源 | 稳定 `challenge_id`；同一题重复注册/重复运行不重复计数 |
| `evidence` | 支撑该经验的产物引用 | 例如 `artifact://sha256/...` |

`tasks`、`runs` 只用于候选池内的 provenance，不写入知识文件正文。

## 3. 成功判定与轨迹

`evolution/trajectory.py` 只读已落盘的事件、attempts 和 `state.json`：

* `SUCCEEDED + VERIFIED` 才归类为 `verified`；
* `SUCCEEDED` 但未通过校验器（`NOT_CHECKED` 等）不算成功；
* 校验器记录 `REJECTED` 时为 `rejected`，并读取真实拒绝原因；
* 预算耗尽、模型失败、停止、取消、中断分别归类为 `exhausted`/`failed`/`stopped`/
  `cancelled`/`interrupted`；
* 读取 `verified_facts`、`open_questions`、`recent_observations`、notes 和候选推导说明；
* 识别重复动作、观察无变化、决定性步骤与拒绝原因。

不需要额外外部判分器。项目运行结束且校验器给出 `VERIFIED` 即成功；没有候选或没有验证
记录时，harness 不会自行宣称成功。`experience reflect --verdict` 保留为历史 run 的可选手工
标注接口，但不是自动闭环的依赖。

## 4. 作用域闸门与敏感信息

经验既不能只对一道题成立，也不能空泛到无法执行。`Lesson.scope()` 在本地做两道检查：

* **too_specific**：拒绝题号（`XBEN-*`/`NATAS*`/…）、运行 ID、具体 IP/端口/域名、
  flag 字面量、长十六进制串、平台令牌、业务对象 ID、base64 串、带序号的实例路径表等；
* **too_general**：`cue` 必须含可观察 token，`next_step` 必须含工具、HTTP 动词、载荷或
  具体操作，`lesson` 不能是空泛建议。

反思前会递归扫描本次运行参数与产物中的答案、Cookie、Authorization、token、密码、主机等，
替换为 `<VALUE>`；模型返回内容也要再过一次脱敏与作用域闸门。模型只能提议，不能直接写入
知识库。

## 5. 候选池、归纳与提升

### 候选池

`indexes/experience_candidates/lessons.jsonl` 是唯一候选源文件，写入使用跨线程/跨进程文件锁
和原子替换。每条记录保存稳定的 `key`、`challenge_id` 列表、证据、运行来源与反馈计数。

* 同一场景、同一内容的不同措辞合并为一个候选，provenance 取并集；
* 支持度按独立 `challenge_id` 计数；同一挑战注册两次或运行两次不会虚增支持度和置信度；
* 每次运行的反思指纹保存在 `processed_runs.json`，相同终态不会重复提炼。

### 归纳

可选步骤（`experience consolidate` 或 `experience.auto_consolidate` 配置为 true）。按
`(scene, type)` 分组交给模型判断“是否讲的是同一件事”，模型只输出成员分组与改写；
本地会重新检查作用域闸门、至少 2 个成员以及合并结果与每个成员的相关性。
归纳操作幂等：已归纳成员不会重复进入下一轮，旧 consolidated 的成员关系会在清理时补齐。

### 提升

`experience promote` 把同时满足以下条件的候选写入知识库：

* `status=active` 且未被合并（`merged_into` / `consolidated_into` 为空）；
* `review_status != pending_review`；
* 独立挑战支持度 ≥ `min_support`（默认 2）；
* 有效置信度 ≥ `min_confidence`（默认 0.6）；
* 通过作用域闸门。

知识文件按场景重建，重复执行不会产生重复条目；文件是候选池的派生视图。每个场景文件使用
以下区块格式，每条经验独立成块，便于 FTS 单独切块和追踪 `lesson_id`：

```markdown
## L-0123456789ab

- 线索（可观察）：HTTP 500 且响应回显 SQL 语法错误
- 经验：数据库报错回显可用于确认输入进入 SQL 语句并定位字段位置
- 下一步（可执行）：用 web.request 给参数加单引号，读取错误中的 SQL 片段
- 类型：验证
- 支持：2 个独立题目
- 置信度：0.76
- 版本：v1
- 检索词：sql syntax error web request ...
```

标题下不写题号、地址或答案；完整 provenance 留在候选池。
旧表格格式仍可被 `_parse_lesson_table()` 读取，但新提升统一写入区块格式。

## 6. 自动注入与效果反馈

### 注入

`core/orchestrator.py` 在 prepare 阶段把任务标题、类别、已选 skill、描述和侦察事实作为查询，
从已提升经验中选取最多 `experience.max_injected_per_run`（默认 3）条。
工具观察后，对 `web.request`、`web.upload`、`web.login`、`web.default_login`、
`artifact.read`、`sandbox.exec`、`target.profile`、`knowledge.lookup` 最多再做一次补充检索，
每次最多补 1 条；整条 run 补充检索搜索次数不超过 `max_supplement_searches`（默认 4）。

注入会记录 `experience.injected` 事件（`L2`），包含：

```json
{
  "lesson_ids": ["L-0123456789ab"],
  "sources": ["knowledge/web/lessons-web-sqli.md"],
  "query": "...",
  "phase": "prepare|observation",
  "count": 1
}
```

同一 run 不重复注入同一 `lesson_id`；注入正文会进入上下文消息，并带上来源路径。
`indexes/experience_corpus/` 的原始运行归档属于 `offline_corpora`，永远不会被 FTS/向量索引
提供给 Agent；只有提升后的经验文件可被检索。

### 反馈与置信度

`record_feedback()` 读取本 run 的 `experience.injected` 事件与终态：

* 每个 `(run_id, lesson_id)` 只记一次；
* 只有 `SUCCEEDED + VERIFIED` 计入 `success_count`，其余终态计入 `failure_count`；
* 置信度围绕 `base_confidence` 做 Beta 平滑（先验强度 8.0），一次失败不会抹掉多题支持；
* 当失败次数 ≥ 2 且失败多于成功时标记 `pending_review`，停止提升/注入；后续出现验证成功
  会恢复为 `active`。失败并不等于经验无用，因此不会自动删除候选；
* `effectiveness()` 和 `experience status` 汇总“命中过经验”与“未命中”两组终态 run 的验证
  成功率、平均步数和平均 token。

## 7. 防污染、审计与维护命令

历史候选池可能包含旧 fallback 机械生成的假教训、单成员 consolidated、跨类型重复、缺失
`challenge_id` 等污染。`experience audit` 检查范围、支持度、重复、知识文件漂移；
`experience cleanup` 在文件锁内完成：

1. 从 run store 回填缺失的 `challenge_id`；
2. 删除无证据且匹配旧错误 fallback 模板的候选（按内容模板，不按题号）；
3. 合并单成员 consolidated 并回退到原始候选，清理悬空引用；
4. 合并精确重复与同场景跨类型语义重复；
5. 重新提升并重建知识文件，刷新 FTS 索引。

`cleanup` 只清理由确定性规则判为无效的历史污染，不按失败次数删除普通经验。

常用命令：

```bash
# 对历史终态真实自主 run 补做反思、反馈和提升
python3 -m ctf_harness.cli experience sync --since 2026-12-01 --consolidate

# 手工反思并提升 / 查看当前状态
python3 -m ctf_harness.cli experience reflect --run <run_id> --promote
python3 -m ctf_harness.cli experience status

# 审计与清理历史污染
python3 -m ctf_harness.cli experience audit --json
python3 -m ctf_harness.cli experience cleanup

# 只查看已提升知识
python3 -m ctf_harness.cli experience lessons --scene web-sqli
```

`tasks solve --reflect` / `solve --reflect` 仍可显式同步触发一次反思；正常自动闭环不依赖该开关。

## 8. 配置

`config/policy.yaml`：

```yaml
experience:
  auto_reflect: true          # 真实自主 run 终态后后台反射
  auto_consolidate: false     # 终态反思后是否顺带归纳
  max_injected_per_run: 3     # 每次 run 最多注入几条经验
  max_supplement_searches: 4  # 工具观察后最多补充检索几次
```

`config/retrieval.yaml`：

```yaml
offline_corpora:
  - experience_corpus
```

## 9. 参考的开源实践

* **Reflexion**（Shinn et al., 2023）：终态轨迹 → 反思 → 反馈到后续尝试。
* **ExpeL**（Zhao et al., 2024）/ **Voyager**（Wang et al., 2023）：经验库、场景检索与多
  episode 支持门槛。
* **Generative Agents**（Park et al., 2023）：将零散观察归纳为高层经验。
* **OpenHands microagents**：经验以可复用的 Markdown 文档形式注入与检索。
* **Agentless**（Xia et al., 2024）：从失败模式中沉淀可操作规则。
