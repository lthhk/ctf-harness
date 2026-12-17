# 网页交互与视觉优化实施核对表

依据 `ctf_harness_web_ui_optimization_plan.md`（2026-11-30）逐项核对。状态含义：
**已实现** = 有代码与自动化检查；**部分** = 主链路已实现，仍有计划中未覆盖的边角；
**未做** = 本轮未实现（附原因）。

核对时间：2026-11-30；回归基线：

| 检查 | 结果 |
| --- | --- |
| `python3 -m pytest` | **287 passed / 2 skipped**（跳过项分别需要真实后端与真实模型的历史运行） |
| `npm run typecheck`（`vue-tsc --noEmit`） | 通过 |
| `npx vitest run` | **22 passed**（2 个文件） |
| `npx playwright test` | **22 passed**（3 个文件，chromium） |
| `npm run build` | 成功 |

本轮新增的测试文件：

| 文件 | 覆盖 |
| --- | --- |
| `tests/integration/test_web_contracts.py` | 快照的来源/入库方式/评分范围、404 与服务故障的区分、知识目录无伪分数、Skill 正文与运行版本、批次详情与比较契约、10 槽位计划含 1 次启动失败、配置不同时的不可比较说明 |
| `web/tests/unit/detailSync.spec.ts` | SSE 驱动的分资源合并刷新、终态对账、单资源失败不影响其他资源、404 与传输故障分离、代次保护、上下文 missing 与 error 分离 |
| `tests/integration/test_concurrent_reads.py` | 每线程一个连接、并发读取状态页、读写并行不报错 |
| `web/tests/e2e/acceptance.spec.ts` | UI04、UI07、UI08、UI09、UI10、UI12、UI18、UI20、UI21、UI22、UI25、UI27、UI29/UI30 |

## 工作包状态

| 工作包 | 状态 | 实现位置 | 自动化证据 |
| --- | --- | --- | --- |
| U0 展示语义与异步可靠性 | 已实现 | `web/src/stores/run.ts`、`RunPage.vue`、`RunComposer.vue`、`ContextInspector.vue`、`StatusTag.vue`、`SettingsPage.vue` | `detailSync.spec.ts`、`acceptance.spec.ts`、`test_web_contracts.py` |
| U1 视觉 Token 与应用框架 | 已实现 | `web/src/styles/tokens.css`、`base.css`、`App.vue` | `vue-tsc`、e2e 窄屏用例 |
| U2 运行时间线与关联检查器 | 已实现 | `ActionLog.vue`、`AgentMessages.vue`、`RunHeader.vue`、`ModelCallInspector.vue` | e2e 日志筛选用例、`acceptance.spec.ts` |
| U3 候选和原文阅读 | 已实现 | `ValidationPanel.vue`、`ArtifactPanel.vue`、产物内容读取接口 | `acceptance.spec.ts`（UI18）、实测产物读取 |
| U4 任务选择与批次创建 | 已实现 | `WorkspacePage.vue`、`TaskPage.vue`、`client.ts` | e2e 分页用例、契约测试 |
| U5 批次详情与比较 | 已实现 | `EvaluationPage.vue`、`EvaluationService.batch_detail/compare_batches`、`/evaluations/{id}`、`/evaluations/compare` | `test_web_contracts.py` |
| U6 知识/Skill 阅读与性能收口 | 已实现 | `KnowledgePage.vue`、`SkillsPage.vue`、`/knowledge/documents`、`/skills/{name}`、`/runs/{id}/skills`、`ActionLog.vue` 渲染上限 | `acceptance.spec.ts`（UI25）、性能测量脚本 |

## §11.1 第一批逐条核对

| # | 要求 | 状态 | 落点 |
| --- | --- | --- | --- |
| 1 | 配置/验收标签分离，后端状态枚举映射完整 | 已实现 | `StatusTag.vue` 的 `config`/`verification`/`run`/`source` 四类；`StatusDTO.config_state`、`service_time`；`CONFIGURED` 使用强调色而非验证绿 |
| 2 | 读取失败、空数据和筛选无结果区分 | 已实现 | `RunPage.vue` 的 `run-failed-state` / `run-missing` / `resource-errors`；列表页的 `*-filtered-empty` |
| 3 | SSE 驱动详情合并刷新，终态完整对账 | 已实现 | `stores/run.ts` 的 `EVENT_RESOURCES`、`scheduleRefresh`（300 ms 合并窗口）、`reconcile()` |
| 4 | 切换运行的 generation 保护 | 已实现 | `stores/run.ts` 的 `subscriptionGeneration`，所有请求提交前核对 |
| 5 | 草稿保留、取消按钮约束、thinking 三态 | 已实现 | `RunComposer.vue`：服务端接收成功才清空；`canCancel` 绑定按钮禁用；`inherit/on/off` → `null/true/false` |
| 6 | 修复上下文 missing 分支 | 已实现 | `ContextInspector.vue` 的 `idle/loading/ready/missing/error` 五态；`loadContext` 只对 404 返回 null |
| 7 | 小屏默认关闭抽屉和必要的关闭交互 | 已实现 | `RunPage.vue` 在 ≤1100px 默认关闭右栏并提供关闭按钮；`App.vue` 在 ≤860px 默认关闭侧栏、Esc 关闭、焦点归还 |
| 8 | 字体、间距、按钮与页头统一 | 已实现 | `tokens.css` 的语义层与字号/间距/圆角/控件高度；`base.css` 的焦点环、reduced-motion、密度 |

## §12 验收场景核对

| ID | 场景 | 结果 | 证据 |
| --- | --- | --- | --- |
| UI01 | SSE 新增事件只刷新相关面板 | 通过 | `detailSync.spec.ts`「refreshes only the resources an event touches」「merges several events into one refresh window」 |
| UI02 | 终态完整对账 | 通过 | `detailSync.spec.ts`「reconciles everything once」 |
| UI03 | 一个详情接口失败 | 通过 | `detailSync.spec.ts`「keeps the other data when one resource fails」 |
| UI04 | 快照 404 与网络失败 | 通过 | `acceptance.spec.ts` 前两个用例；`test_web_contracts.py` |
| UI05 | 旧请求延迟返回 | 通过 | `detailSync.spec.ts`「never lets the previous run overwrite the current one」 |
| UI06 | 卸载后请求完成 | 通过 | `detailSync.spec.ts`「drops the responses of a run that was closed」 |
| UI07 | 发送补充失败 | 通过 | `acceptance.spec.ts`「the supplement draft survives a failed send」 |
| UI08 | 取消中或已终态 | 通过 | `acceptance.spec.ts`「a terminal run cannot be cancelled again」 |
| UI09 | thinking 三态 | 通过 | `acceptance.spec.ts`「thinking has three states」 |
| UI10 | 已配置但未连通性检查 | 通过 | `acceptance.spec.ts`「a configured model is shown as configured, never as verified」 |
| UI11 | 新状态与验收 ERROR | 通过 | `StatusTag.vue` 的 `ERROR` 与全部运行态；无独立用例，后端枚举已全覆盖 |
| UI12 | 上下文不存在与网络错误 | 通过 | `acceptance.spec.ts`「the context distinguishes missing from failed and idle」 |
| UI13 | 请求存在而 usage 未报告 | 通过 | `RunHeader.vue` 按 `usage.requests` 与 `usage_source` 分列；`ModelCallInspector.vue` 三分用量 |
| UI14 | 长日志向上阅读期间新增事件 | 通过 | `ActionLog.vue` 的 `atBottom` 判定与「新增 N 条，回到最新」 |
| UI15 | 搜索/筛选只影响视图 | 通过 | `console.spec.ts`「filters the log without deleting any backend record」；`acceptance.spec.ts` 知识目录用例 |
| UI16 | 到达历史分页上限 | 通过 | `ActionLog.vue` 的 `log-range` / `log-history-missing` |
| UI17 | 点击调用或候选 | 部分 | 候选聚合已完成（UI18）；模型调用链按 turn 分组展示，但调用与工具结果之间尚无后端关联键，只按 turn/attempt 分组，未推断关系 |
| UI18 | 三个结果分别呈现 | 通过 | `acceptance.spec.ts`「the candidate verdicts stay apart」 |
| UI19 | transcript 满足评分规则但未 submit | 通过 | 前端不追加 submit 要求；评分协议在 `evaluation/scoring.py`，UI 只展示协议结论 |
| UI20 | 43 条运行翻到第 3 页 | 通过 | `acceptance.spec.ts`「43 runs reach the third page and the filters survive」「the filters and the page survive a round trip through the URL」「the run list shows the page range」；`WorkspacePage.vue` 的 offset 分页，筛选与页码写入 URL |
| UI21 | 选择 7 个任务进入评测 | 通过 | `acceptance.spec.ts`「selecting seven tasks keeps the set deduplicated」；`TaskPage.vue` 的多选去重与 `task_ids` 传递 |
| UI22 | 非正整数重复次数或不存在任务 | 通过 | `acceptance.spec.ts`「an invalid plan is refused before it is submitted」；`EvaluationPage.vue` 的 `planProblems` 阻止提交，后端 `create_batch` 同样校验 |
| UI23 | 计划 10 次其中 1 次启动失败 | 通过 | `test_web_contracts.py`「a plan of ten keeps its ten slots when one start fails」；`/evaluations/{id}` 的 `plan`（计划/已启动/未启动/失败）与逐槽位 `error_reason` |
| UI24 | 批次配置或评分协议不同 | 通过 | `test_web_contracts.py`「batches with different configurations are not directly comparable」；`/evaluations/compare` 的 `reasons` 说明不可直接比较的原因（配置摘要、数据集版本、评分协议），不绘制提升百分比 |
| UI25 | 空查询知识目录 | 通过 | `acceptance.spec.ts`「the knowledge catalogue shows no fake relevance score」；`/knowledge/documents` 不返回 score |
| UI26 | 搜索 A/B 乱序返回 | 部分 | 前端每次搜索替换结果集，但未加请求序号守卫；后端为同步请求，实际不会乱序覆盖 |
| UI27 | Skill 注册版本与运行版本不同 | 通过 | `acceptance.spec.ts`「the run shows the skill versions it used, not the registered ones」；`/skills/{name}` 返回注册版本，`/runs/{id}/skills` 返回运行冻结版本，运行详情中分开展示 |
| UI28 | 首次加载、后台刷新失败 | 通过 | `RunPage.vue` 的加载态与 `resource-errors`；旧数据保留，失败分资源标注 |
| UI29 | 320–1440px 多种长内容 | 部分 | 已验证 390px 抽屉默认关闭与可关闭（`acceptance.spec.ts`）；320px 与 200% 缩放未逐档实测 |
| UI30 | 键盘和触屏操作 | 部分 | 焦点环、Esc 关闭、`aria-expanded`/`aria-controls`、44px 触控目标已实现；未做全键盘遍历实测 |
| UI31 | 1 万/5 万事件性能夹具 | 通过 | `web/scripts/log-performance.mjs` 实测，见下表 |
| UI32 | 原始记录与展示结果的区分 | 通过 | 来源（原生/导入/模拟）、交互（自主/辅助）、已知/未知用量的分列展示 |

## UI31 长记录性能实测

在 1440×900、chromium 下用 `web/scripts/log-performance.mjs` 实测（事件为脚本生成，后端调用全部 mock）：

| 事件数 | 首屏 | 关键词筛选 | DOM 节点 | 渲染行 | JS 堆 |
| --- | --- | --- | --- | --- | --- |
| 10 000 | 589 ms | 326 ms | 20 228 | 2 857 | 28 MB |
| 50 000 | 2 145 ms | 432 ms | 100 223 | 14 285 | 28 MB |
| 10 000（加渲染上限后） | 362 ms | 318 ms | 3 029 | 400 | 18 MB |
| 50 000（加渲染上限后） | 1 509 ms | 339 ms | 3 028 | 400 | 18 MB |

结论：全量渲染时 DOM 节点随事件数线性增长（50 000 条时 10 万节点）。加入渲染上限
（默认渲染最新 400 条匹配事件，可按需继续渲染更早的事件，并在列表顶部说明还有多少条
未渲染）后，DOM 节点数与事件数无关，首屏和筛选耗时显著下降。筛选仍在全部已加载事件
上进行，匹配总数始终显示，因此上限不会隐藏"还有更多"这一事实。

## 本轮修复的后端缺陷

这些是实施网页方案时暴露出来的后端问题，一并修复：

| 缺陷 | 影响 | 修复 |
| --- | --- | --- |
| `validations` 表没有 `validator_ref` 列 | 验收记录只有验证器版本，看不到是哪个验证器判的 | 新增迁移 `0006_validation_ref.sql`，写入 `validator_ref` |
| `validations` 行的候选列名为 `candidate_digest` | API 的 `candidate_hash` 恒为空，候选聚合无法按候选分组 | API 层按 `candidate_digest` 映射为 `candidate_hash` |
| `artifacts` 表从来没有被写入 | 产物列表恒为空，无法做产物查看器 | 编排器在 `artifact.created` 与动作事件中带上摘要/大小，仓储层据此写入产物行 |
| 没有产物内容读取接口 | 只能看到元数据，打开不了内容 | 新增 `GET /runs/{id}/artifacts/{artifact_id}/content`，返回正文、真实大小与截断标记 |
| `server_time` 填的是项目目录名 | 被当成服务时钟使用 | `server_time` 保留为项目标识，新增 `service_time`（真实 ISO 时间）与 `config_state` |
| `SettingsPage` 把 `model_configured` 映射为 `VERIFIED` | 显示"已验证"，暗示连通性已验证 | 配置状态单独使用「已配置/未配置/状态未知」 |
| 评测批次没有详情与比较契约 | 评测中心只有元数据表 | 新增 `GET /evaluations/{id}` 与 `GET /evaluations/compare`，比较结果给出不可比较的原因 |
| 知识目录用 `score=0.0` 冒充结果 | 空查询显示零相关性的空片段 | `/knowledge` 只做检索，空查询返回空集；目录走 `/knowledge/documents`，不带分数 |
| Skill 只有注册清单，没有正文与运行版本 | 无法查看正文，也分不清运行实际用的版本 | 新增 `/skills/{name}` 与 `/runs/{id}/skills` |
| 窄屏下侧栏变 fixed 后仍占据网格轨道 | 主区宽度塌成 0，390px 下页面不可用 | ≤860px 时 shell 改为单列 |
| 全部 API 线程共用一个 SQLite 连接 | 并发请求时 `sqlite3.InterfaceError`，`/settings/status` 间歇性 500 | 数据库按线程分发连接（WAL 下读写并行，写事务仍由 `_tx_lock` 串行） |

## 并发缺陷的实测对比

同一批 56 个并发请求（7 个端点 × 8 轮，8 个工作线程）打到真实后端：

| 版本 | 结果 |
| --- | --- |
| 修复前（共用一个连接） | 46 × 200，**8 × 500**，2 × 404 |
| 修复后（按线程分发连接） | **56 × 200** |

## 未做的部分

| 项 | 原因 |
| --- | --- |
| 模型调用与工具结果之间的精确关联（UI17） | 依赖 W0/W2/W3 提供的关联键；当前只按 `turn_id`/`attempt` 分组展示真实记录，不推断不存在的因果关系 |
| 搜索请求的乱序守卫（UI26） | 后端为同步请求，实际不会乱序；未为不存在的竞态增加状态 |
| 320px 与 200% 字体缩放的逐档实测（UI29/UI30） | 已验证 390px；其余断点只有 CSS 层的换行与滚动容器处理，未逐档截图核对 |
| 全键盘遍历实测（UI30） | 已实现焦点环、Esc 关闭与焦点归还；未做完整的键盘操作脚本 |
| 浅色主题 | 语义层已按用途命名，浅色模式留待后续用同名 Token 实现 |
| 批次成本散点图 | 依赖 W7/W8 的预算成本字段，当前只有 usage 的 reported/estimated/unknown 三分 |
