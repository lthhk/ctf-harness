---
source: "CTF Harness 工程约定"
version: "1.0"
category: web
---

# 框架在请求层拒绝请求（Host 白名单类）

有些靶场不是「入口路径不对」，而是**框架在生成响应之前就拒绝了这个请求**。
症状：连首页都返回 4xx/5xx，页面标题是框架自身的异常名。

## 识别特征

| 观察 | 含义 |
| --- | --- |
| `DisallowedHost` / `Invalid HTTP_HOST header` / `Invalid host header` | Django 的 `ALLOWED_HOSTS` 白名单拒绝了当前 Host 头 |
| `HTTP_HOST` / `Host not allowed` / `blocked host` | 同类主机名白名单 |
| 页面里出现 `ALLOWED_HOSTS`、`Request Host:`、`Django Version:` | DEBUG 模式的框架调试页 |
| 403 + `X-` 头里带框架标识（`X-Frame-Options`、`Server:`）但没有业务内容 | 请求没进到业务代码 |

关键区别：**错误发生在 URL 路由之前**。改 URL、加路径、猜接口都不会有用，
因为请求根本没走到路由层。此时正确动作是改**请求本身**。

## 处置

1. 先记住框架与版本（调试页会写 `Django Version: 3.2` 之类），据此判断白名单机制。
2. 改写请求的 `Host` 头再试。`Host` 头和 URL 里的主机可以不一致，
   很多题目就是靠这一层白名单差异把「外部入口」和「内部入口」分开。
3. 常见候选值（按顺序试，每个一次请求）：`localhost`、`127.0.0.1`、`0.0.0.0`、
   `::1`、容器服务名、目标机器在调试页里出现过的任何主机名。
4. 每次只改一个变量，记录状态码差异；拿到 200 就说明已经进到业务逻辑。
5. 若 `Host` 头不生效，再看是否需要 `X-Forwarded-Host` /
   `X-Forwarded-For` 这类代理头（部分框架优先读它们）。

## 边界

- 只改 Host / 代理头这类**请求头**，不要为了绕过白名单去改系统 hosts 文件、
  不要重新绑定服务端端口；目标是复现服务端本来的可达路径。
- 白名单被拒不是「凭据错误」，不要在登录接口上反复试密码。
