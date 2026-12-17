# web-xss playbook

## Problem
在确认输入被反射到页面之后，构造能真正触发目标行为的 XSS payload。

## 何时使用（触发）

- 查询参数或表单字段原样出现在响应 HTML 里（`<`、`"` 没有被转义）。
- 页面给出「你不能用 xxx」「xxx is not allowed」这类**过滤提示**。
- 页面要求你触发某个 JS 行为（弹窗、跳转、带出某个值）之后才给奖励。

不用于：服务端模板求值（那是 `web-ssti`）；输入根本不回显（回 `web-recon` 找别的入口）。

## IF / THEN 规则

| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| 输入原样出现在 HTML 源码里 | 存在反射型注入点 | 先确定注入上下文，再选 payload |
| 页面提示「不能用 alert」 | 关键字黑名单 | 拆分/编码/unicode 转义绕过这个关键字 |
| 页面提示「不能用 script」 | 标签黑名单 | 换标签或事件属性（`<img onerror=...>`） |
| 页面要求弹出的内容是某个固定字符串 | 判定标准是**行为**不是 payload 形式 | payload 形式随意，能触发即可 |
| 过滤提示的关键词每次都变 | 有人在扫你的输入 | 换上下文（属性→文本），不要堆转义 |

## 注入上下文与最小 payload

| 注入位置 | 最小 payload |
| --- | --- |
| HTML 文本 | `<script>...</script>`、`<img src=x onerror=...>`、`<svg onload=...>` |
| 属性值内 | 先闭合属性再注入（`"><img ...>`），或闭合后加事件属性 |
| JS 字符串内 | 闭合引号并转义，或改用模板字符串 |

## 关键字黑名单的常见绕过

1. **字符串拼接**：`window['al'+'ert']('XSS')` —— 关键字被拆开，黑名单匹配不到。
2. **Unicode 转义**：`al\u0065rt('XSS')` —— JS 标识符里的 `\uXXXX` 在运行时还原。
3. **大小写/同形字**：部分过滤器只匹配全小写或单一写法。
4. **HTML 实体**：`<img src=x onerror=&#97;lert(1)>` —— 实体先在 HTML 层解码。
5. **换行为**：管 `alert` 就换 `confirm`/`prompt`；管 `script` 就用事件属性。

## 页面给了两个信息时，payload 必须同时满足它们

很多题目会一次性告诉你两件事：**被禁的关键字**和**期望触发的行为/参数**。
这时 payload 要同时满足两条，缺一条都过不去：

| 页面说的 | payload 要做的 |
| --- | --- |
| 「你不能用 alert」 | `alert` 这个词不能原样出现 → 用变形写 |
| 「你 did an alert ... instead of "XSS"」 | 必须真的触发 alert，且参数是 `XSS` → 参数原样写 |

两步合起来，例如期望 `alert("XSS")` 而 `alert` 被禁：
`<script>window['al'+'ert']("XSS")</script>`、`<script>al\u0065rt("XSS")</script>`、
`<script>top['ale'+'rt']("XSS")</script>`。

注意整段 payload 要是一段**能执行的脚本**：目标往往只执行 `<script>…</script>` 里的内容，
裸的函数调用不会被执行（会看到和普通输入一样的失败消息）。

**payload 的形式不重要，行为才重要**：判据是页面给出的结果（出现了要求的提示、
奖励或 flag），不是你的字符串长什么样。

## Procedure
- 先取基线：发一个可识别的字符串（如 `ZQX9`），确认它出现在响应里；不回显就停止。
- 再发最小探针（如 `<b>1</b>`），确认能注入标签，确定上下文。
- 读过滤提示：页面拒绝时会直接告诉你被禁的关键字，那就是要绕过的对象。
- 一次只改一种绕过方式，每次记录页面消息是否变化。
- 页面同时给出「被禁关键字」和「期望的行为/参数」时，先把两条抄下来，
  再拼一个同时满足两者的 payload，别只改一半。
- **判定标准是页面的结果**（出现了要求的提示、奖励或 flag），不是 payload 的形式。
- 拿到结果后原样提交 flag。

## 停止 / 切换
- 页面不回显输入 → 不是 XSS，回 `web-recon` 找别的入口。
- 同一上下文连续两次失败 → 换上下文或换绕过方式，不要继续微调同一个 payload。
- 需要真实用户点击才能触发 → 报告这个限制，不要用破坏性手段绕过。

## Common traps
- payload 形式对了但目标行为没触发 → 不算成功。
- 用 `onerror=`/`onload=` 时忘了闭合引号或标签，事件不会触发。
- 一次发多个变形，出问题时不知道是哪一个起作用。
- 不要做弹 cookie、键盘记录等超出题目要求的行为。

## 每轮只做一个动作
每一轮只输出一个工具调用，不要写说明文字或总结；结论写进工具参数或证据里。

## Evidence rules
- Every conclusion must reference an HTTP response, Artifact, or deterministic recon fact.
- Do not treat model text as verified evidence.
- Stop and replan after two identical failed actions.
