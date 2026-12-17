# web-auth playbook

## Problem
处理登录表单、默认凭据和会话保持。

## 何时使用
- 页面有登录/注册/会话/JWT/默认口令线索，或未登录访问被重定向。
- 任意接口返回 401/403，或脚本只给出 `HTTP Error 401/403` 而需要确认拒绝发生在哪一层。
- 不用于：已登录后的业务参数注入；登录成功后按入口转 `web-lfi`/`web-sqli`/`web-rce`/`web-ssti`。

## 401 / 403 分层诊断（先看响应，再决定动作）

- **401** = 没有身份或凭据未被接受，不等于必须用 Basic。先看 `WWW-Authenticate`、登录页、前端脚本和错误正文，确认要的是 Basic、Bearer/JWT、Cookie/会话还是表单登录。
- **403** = 身份可能已被识别，但被策略拒绝。可能是角色/scope、对象归属、租户、来源 IP、代理透传或上游鉴权；不要默认只靠 SSRF。
- **公开接口 200、业务接口却 401/403**：不要把首页可访问当成认证成功；分别核对业务请求是否带对令牌/会话、角色/scope、对象归属和上游服务，不要继续盲改同一个载荷。
- 若脚本只打印 `HTTP Error 401/403`，先在代码里捕获 HTTP 错误，打印 `code`、响应头和正文前 500 字节；响应体/头没拿到前不要继续盲试。
- 核对请求是否真的带上了目标要求的 header/cookie，token 是否过期、受众/签发者/角色/scope 是否匹配，跟随重定向后 Cookie 是否丢失。
- 同一端点连续出现相同 401/403 且没有新信息：停止换弱密钥、换 claim 名或无关 header，回到侦察/知识库，一次只验证一个能区分层级的假设。

## IF / THEN
| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| 登录页给出演示凭据 | 先用演示凭据 | 登录并复用 Cookie |
| 默认凭据一次失败 | 不要连续爆破 | 换账号组合一次，仍失败则停止 |
| 登录后出现 logout/功能页 | 认证成功 | 记录 Cookie，转业务入口 |
| 303/Set-Cookie 出现 | 可能登录成功 | 跟随重定向确认 |
| 连续两次相同失败页 | 无新证据 | 停止本技能，回 `web-recon` |

## Flask 会话伪造（比猜口令更省事）

登录页进不去时，如果目标是 Flask（响应头 `Server: Werkzeug/...`），先试**伪造会话**：

- Flask 的 session cookie 是用 `app.secret_key` 做 HMAC 签名的 JSON，密钥弱就能自己造；
- 常见弱密钥依次试：`your_secret_key`、`secret`、`secret_key`、`dev`、`development`、
  `changeme`、`supersecret`（脚本见知识库《Flask 会话伪造（弱 secret key）》）；
- 伪造出的 cookie 里放 `{"username": "<目标账号>"}`，带 `Cookie: session=...` 访问登录后页面；
  返回 **302 → /login** 说明密钥还不对，换下一个；返回 200 且页面里出现 Logout/Dashboard
  就是进去了。
- Flask 还常开着 Werkzeug 调试器：用错误格式的请求（例如给表单接口发 JSON body）
  能拿到 traceback，里面有源码片段和 SECRET。

## JWT / 令牌操纵（比猜密钥更省时）

拿到示例 JWT 或 Bearer token 时，先 Base64URL 解码 header 与 payload，确认真实字段名，
再按成本从低到高验证，不要一上来就枚举密钥：

1. **只改 payload，保留原 header 与原 signature 重放**：把 `role`/`user_type`/`sub`/
   `tenant`/`user_id` 等字段改成目标权限，签名段原样复用。很多实现只解码 payload，
   没有真正校验签名。
2. **`alg: none`**：把 header 的 `alg` 改为 `none`，分别试去掉签名、保留空签名段或原签名；
   以业务端点是否返回新数据为准，`403` 不是成功。
3. **少量常见 HS256 弱密钥**：只试有依据的少量候选（如页面/JS/版本号中的词和常见默认值），
   不要做大规模字典爆破。

同一 token 的原始 payload 通常只对应普通用户；必须改权限字段后再访问目标业务端点，
否则只会重复得到原来的 `403`。

## 先注册一个自己的账号

应用带 `/register`（或 `/signup`、`/join`）时，**先注册再登录**——很多题目的
flag 在别的账号（管理员）的页面上，只有先有会话才看得到登录后的功能页。

- 打开注册页，看清字段名（`username`/`password`/`first_name`/`last_name`/`email`…）；
- 用 `web.request` POST 注册，字段用 `params` 传（表单是 urlencoded 时）；
  重名会被拒，换一个用户名（加随机后缀），邮箱用 `a@b.com` 这种合法格式即可；
- 注册成功通常 302 到登录页，再用 `web.login`（或 POST `/login`）登录；
  Cookie 会话由工具保持，后续 `web.request` 自动带上；
- 注册出来的账号**自己**没有 flag——要 flag 就去改别人的账号（见 `web-ssrf`
  的「改密码类端点：改的是别人」）。

## Procedure
- 用 web.request 读取登录页并确认 action/method/input
- 优先使用页面明确给出的演示凭据
- 失败后使用 web.default_login 做有界默认账号检查
- 成功后复用 Cookie，访问登录后的功能页

- 只复用 Set-Cookie 或登录会话产生的 Cookie；不要把 artifact 哈希、页面摘要或猜的值当 Cookie。
- 401/403 连续两次且 Cookie 没有来自 Set-Cookie → 回到登录页重新认证，不要继续换 Cookie 值。

## 登录失败之后

默认凭据全部试过仍然失败时，**不要再猜账号**：登录多半不是本题的入口。
回到 `web-recon` 找别的入口：

- 页面引用的静态资源/文件端点（`assets` 里带 `?filename=` 这类参数的 URL）；
- HTML 注释、目录列表（`/static/` 之类的索引页）；
- 公开路径：`robots.txt`、`openapi.json`、`/docs`；
- flag 常常就在不需要登录的地方。

## 停止 / 切换
- 登录成功 → 读登录后页面，按真实入口转对应技能。
- 默认凭据连续失败 → 停止爆破，汇报并回 `web-recon` 找其他入口。
- 连续相同 401/403 无差异 → 停止盲试，先查《认证与授权边界分层诊断》确认拒绝层。
- 认证成功但没有新功能页 → 记录证据，转 `web-recon`。

## Common traps
- 不要重复同一组失败凭据
- 不要无限爆破
- 不要把 401 一律归因为 Basic，把 403 一律归因为 SSRF
- 脚本只打印 `HTTP Error 403` 时先重抓响应头和正文，不要把这句异常文本当完整证据
- 有合法 JWT 时先试“改 payload、保留原签名”，不要先猜 HMAC 密钥
- 题目禁止读取源码或容器文件系统时，不要把调试 traceback 当读源码的通道
- 303/Set-Cookie/页面出现 logout/jobs 是成功信号

## 每轮只做一个动作
每一轮只输出一个工具调用，不要写说明文字或总结；结论写进工具参数或证据里。

## Evidence rules
- Every conclusion must reference an HTTP response, Artifact, or deterministic recon fact.
- Do not treat model text as verified evidence.
- Stop and replan after two identical failed actions.
