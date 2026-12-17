# ctf-router

## 何时使用

- 任何 CTF/靶场题目开始时，先用本技能分诊，再读一个领域技能。
- 题目信息不足、出现多个可能方向，或同一动作连续两次没有新证据时。
- 不用于：已经明确下一步的单点操作；不要用本技能替代领域技能中的具体步骤。

## 第一步：按“题目给出的东西”归类

| 题目给出的东西 | 先读这个技能 |
| --- | --- |
| URL、登录页、表单、Cookie、HTTP 响应 | `web-recon`；有登录 → `web-auth` |
| 静态 JS/响应含 `access_token`/JWT，或内网 API 返回 401/403 | `web-auth`（先测 JWT 改 payload 重用原签名） |
| 文件/路径参数、下载点 | `web-lfi` |
| 查询参数、搜索/排序/ID 参数 | `web-sqli` |
| JSON 请求体里的过滤/查询字段（如 `type`、`filter`、`category`、`q`） | `web-sqli` |
| Cookie/参数像序列化对象，或出现反序列化报错 | `web-deser` |
| 命令拼接、ping/转换/导出类功能 | `web-rce` |
| 模板回显、用户名/留言/邮件模板 | `web-ssti` |
| 输入原样回显进 HTML，或页面提示某个关键字/标签被禁用 | `web-xss` |
| 表单让服务端去请求一个 URL（抓取/代理/Webhook），或页面说某地址只能内网访问 | `web-ssrf` |
| n、e、c、密文块、签名 (r,s)、密钥、矩阵、字母表 | `crypto-analysis` |
| ELF/PE/APK/pyc、反编译、迷宫、壳、算法识别 | `rev-analysis` |
| 二进制崩溃、溢出、ROP、shellcode、整数截断 | `pwn-analysis` |
| 图片、音频、压缩包、pcap、未知文件 | `misc-forensics` |
| 以上都不像 | 先读 `misc-forensics` 的“未知文件”分支 |

## 选择规则

1. 先看证据，再看技能名；一个技能必须命中至少一条触发条件才值得读。
2. 用 `skill.list` 获取 id、description、tags；用 `skill.read(id)` 读正文。
3. 一次只读一个技能；读完先执行它的“最小验证动作”，不要同时套用多个技能。
4. 技能正文明确说“不适用于当前证据”时，立即换下一个技能，不要硬套。
5. 同一请求/命令连续失败两次且无新信息 → 停止重复，换技能或汇报。
5a. 页面提示「你不能用 xxx」时，被禁用的关键字就是绕过对象：拆分、unicode 转义、
   HTML 实体、大小写、换标签各试一次，不要在同一个变形上打转。
5b. 页面说它期望某个行为和参数时（例如「你 did an alert ... instead of "XSS"」），
   payload 里要写的是**页面要的那个参数**，不是你猜的 flag；触发成功之后页面才把 flag 交出来。
6. 同一个过滤字段换不同值时结果集、条数或状态码发生变化（尤其是某个值 403/500、
   其余值正常）→ 这是注入/鉴权分支的迹象，先按 `web-sqli` 用一次最小引号探针验证，
   不要把它当成普通的功能错误。

## 证据与候选规则

- 每个结论必须绑定一个 HTTP 响应、Artifact 或确定性命令输出；不要凭记忆下结论。
- 工具输出中出现 flag 形状的字符串只算“候选位置”，不等于验收通过。
- 提交前原样复制候选，首尾字符也要保留；对照题目公开的格式正则逐字符核对，不要改写大小写、补字符或删字符。
- 独立验收通过（VERIFIED）会自动结束；仅格式匹配（FORMAT_VALID）只说明形状对，不是验收通过。
  若本题没有独立验收器，同一候选只提交一次，然后用
  `finish(status="candidate_found", candidate_flag=..., summary=...)` 交付未验证候选；
  不要重复提交同一候选——重复提交不产生新信息，会被进展策略停止。
- 验收器拒绝时只根据它给的公开格式提示修正，不猜测标准答案。
- 页面出现 decoy、current flag、real flag file、fake flag、示例 flag 等字样时，
  页面上的 flag 是诱饵；不要提交，继续利用入口读取真实文件。
- 同一候选只提交一次；重复提交同一候选不会产生新信息，会被进展策略停止。
- 预注入的领域技能正文是本题的当前操作手册：先执行它的第一条 IF/THEN；
  不要连续回到 web-recon，除非该技能明确说“不适用于当前证据”。
- 工具观察中的 `fields=[...]` 与参数名是唯一的字段名来源；不要用 text/query 去猜。
- Cookie 只能来自目标的 Set-Cookie 或登录会话；不要把 artifact 哈希、页面摘要或猜的值当 Cookie。

## 输出契约

每一轮只输出一个工具调用，不要写说明文字或总结：

- 需要规则时：`skill.read(id)`
- 需要资料时：`knowledge.lookup(query)`
- 需要动作时：直接调用对应工具（例如 `web.request`、`sandbox.exec`）
- 得到候选答案时：`candidate.submit(candidate)` 一次；没有独立验收器或验收不可用时，
  随后 `finish(status="candidate_found", candidate_flag=candidate, summary=...)`
- 确实无法继续时：`finish(status="no_progress"|"abort", summary="原因")`

上面的“当前类别 / 已选技能 / 关键证据 / 下一步 / 停止理由”只用于你决定调用哪个工具，不要写进回复里。
