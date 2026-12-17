---
source: "harness 自建（Natas Cookie 判据关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：Cookie 判据（没登录就说你没登录）

## 一句话做法（natas cookie loggedin 判据）

页面说「You are not logged in」但**没有登录表单** → 判据在 Cookie 里：
用 `headers={"Cookie": "loggedin=1"}` 再取一次页面。

先用源码/响应头里的 `setcookie(...)` 读出**真实的 Cookie 名和值**，别靠猜。

检索词：natas cookie loggedin 判据 setcookie


## 识别

页面回 *Access disallowed. You are not logged in*，**但页面上没有登录表单**——
说明「登录」不由表单判定，而由请求里的 Cookie 判定。

## 做法

常见 Cookie 名与值：

| 名字 | 值 |
| --- | --- |
| `loggedin` | `1` / `true` |
| `login` | `1` / `true` |
| `authorized` | `1` / `true` |
| `auth` | `1` / `true` |
| `isadmin` | `1` / `true` |

在请求头里带上：

```
headers={"Cookie": "loggedin=1"}
```

页面从 *Access disallowed* 变成 *Access granted. The password for natasN is XXXXX* 时，
那一行里的 XXXXX 就是答案。

## 拿到 Cookie 名再确认

- 页面顶部的 `wechallinfo` 脚本、源码里的 `setcookie("...")`、响应头 `Set-Cookie`
  都会给出真实的 Cookie 名与值——**先读出来再拼**，不要靠猜。
- 若页面说明 Cookie 被加密（XOR / base64），走加密那条：
  源码里写了被加密的**默认明文**，用它和密文逐字节异或即可恢复密钥，
  详见知识库《Natas：XOR 加密 cookie》。
