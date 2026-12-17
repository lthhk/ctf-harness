---
source: "通用 Web 认证与授权边界经验（阶段三 401/403 失败复盘）"
version: "1.0"
category: web
---

# 认证与授权边界分层诊断（401 / 403）

检索词：401 403 unauthorized forbidden authentication authorization bearer jwt access_token cookie session www-authenticate role scope tenant owner proxy gateway token expired audience 认证失败 权限拒绝 鉴权边界

适用于目标返回 401/403，或脚本/代理只给出了 `HTTP Error 401/403` 的情况。核心原则：**先确定拒绝发生在哪一层，再一次只验证一个能区分层级的假设**。

## 先区分 401 与 403

| 状态 | 通常含义 | 不能直接得出的结论 |
| --- | --- | --- |
| 401 Unauthorized | 没有身份，或身份凭据没有被接受 | 不一定是 HTTP Basic；也可能缺 Bearer/JWT、Cookie/会话，或凭据过期/格式不对 |
| 403 Forbidden | 请求可能已有身份，但被策略拒绝 | 不一定只能靠 SSRF；也可能是角色/scope、对象归属、租户、来源 IP、网关/代理透传或上游鉴权 |

## 第一优先：把上游响应拿回来

如果脚本只打印了 `urllib.error.HTTPError: HTTP Error 403: Forbidden`，说明响应正文和响应头已经丢失。先改抓取代码，而不是继续猜载荷：

```python
try:
    response = opener.open(request, timeout=10)
    code = response.getcode()
    headers = dict(response.headers.items())
    body = response.read(500)
except urllib.error.HTTPError as exc:
    code = exc.code
    headers = dict(exc.headers.items()) if exc.headers else {}
    body = exc.read(500) if exc.fp else b""
print(code, headers, body.decode("utf-8", errors="replace"))
```

重点看：

- `WWW-Authenticate` 指明的是 `Basic`、`Bearer` 还是其他方案；
- 响应正文是否区分“缺少凭据”“token 无效/过期”“权限不足”“对象不存在”；
- 响应头里是否有代理、网关、上游服务名或追踪标识；
- 你实际发出的 `Authorization`、`Cookie`、来源头是否真的到达了这一层。

如果公开/健康接口返回 200，而业务接口返回 401/403，说明“服务可达”不等于“这次业务请求带对了身份”：把公开接口当基线，只对业务请求逐层检查认证方案、token/会话、角色/scope、对象归属和上游转发。

## 按层排查（一次只验证一层）

| 层 | 可观察线索 | 最小验证 |
| --- | --- | --- |
| 请求是否带对了凭据 | 目标声明 Bearer/Basic/Cookie，但请求头缺失或被覆盖 | 用工具原生参数或显式 header 重发同一请求，对比状态码与响应正文 |
| 认证方案 | `WWW-Authenticate`、登录页、前端脚本、OpenAPI 或错误消息 | 按挑战指定的方案携带凭据；不要把所有 401 都当 Basic |
| token/会话本身 | JWT 的 `exp`/`nbf`/`aud`/`iss`、Cookie 是否来自本次登录、重定向中是否丢 Cookie | 解码并核对 claims；重新登录取得新会话；确认跟随重定向后 Cookie 仍在 |
| 角色/scope/权限 | 返回“admin/role/scope/permission required”，或不同身份结果不同 | 用已有身份和可观察的权限差异做对照，不连续枚举无关 claim 变体 |
| 对象归属/租户 | 同一路径对不同 id/tenant 返回不同状态，或 403 与 404 混用 | 固定身份，只改一个对象标识，看是否出现授权差异 |
| 来源/网络层 | 仅 localhost/内网可访问、代理返回统一 403、`X-Forwarded-*` 被清洗 | 先确认是否真有服务端代取入口或可信转发路径，再决定 SSRF/代理方向 |
| 上游服务鉴权 | 外层接口 200/502，正文里包装了上游 401/403 | 让脚本保留上游状态码、响应头和正文，再单独分析上游服务 |

## 连续拒绝时的停止条件

- 同一端点连续多次 401/403 且响应正文、响应头没有新信息：停止换弱密钥、换 claim 名或换无关 header 的盲试。
- 先检查是否一直在测试同一个校验层（例如只在改 payload，却从未确认请求真的带了 token；或只怪负载，却从未看上游响应体）。
- 每轮只提出一个可区分假设，并说明“如果成立应观察到什么”。没有预期差异的变体不要发。
- 需要尝试弱密钥或权限字段时，只做有依据的少量验证；若连续无差异，回到侦察和响应内容，不扩大字典。
- 认证成功后，先访问一个已知受保护功能页确认真实有效，再推进到业务接口；不要把某个业务端点的 403 自动解释成“整体未认证”。

## 与工具和技能配合

- `web.request` / `web.upload` 支持 `basic_auth`、显式 `headers` 和 `cookies`；使用页面/响应指定的方案，而不是自己猜。
- 用 `sandbox.exec` 发请求时，务必打印状态码、关键响应头、响应前若干字节；不要只打印异常字符串。
- 观察中出现 `auth_hint:`、`forbidden_hint:`、`http_auth_hint:` 时，先按上面的分层表确认，再决定下一步。
