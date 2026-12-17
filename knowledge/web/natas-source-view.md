---
source: "harness 自建（Natas 读源码关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：读源码（注释与 View sourcecode）

## 一句话做法（natas sourcecode index-source 读源码）

页面写着「rightclicking has been blocked」或给了 `View sourcecode` 链接 →
**直接请求那个链接**（多半是同目录的 `index-source.html`），
web.request 拿到的就是 HTML 原文，答案常在 `<!-- -->` 注释里。

源码里真正要看的四样：判据（cookie 名 / 字段名）、`include` 的文件、
比较的字符串、过滤器的 `preg_match` 正则。

检索词：natas sourcecode index-source 读源码 注释 view source


## 识别

两种典型信号：

- 页面明说 *You can find the password for the next level on this page, but rightclicking has been blocked!*
  —— 它禁的是**右键查看源代码**，不是禁止你请求 HTML 原文；
- 页面上有 `View sourcecode` 链接（多数关卡指向同目录的 `index-source.html`）。

## 做法

- `web.request` 拿到的就是**HTML 原文**。别只看 observation 里的
  `visible_text`（那是渲染后的可见文本），要看原始响应里的注释。
- 源码常在 `<!-- ... -->` 注释里，直接出现下一关的口令；
- 有 `View sourcecode` 链接就**把它当 URL 直接请求**：
  链接的 href 就是同目录下的 `index-source.html`（或 `index-source.txt`）。
- ⚠️ **有的关卡根本不给这个链接**（实测 natas19 的首页就没有）。
  这时**直接试同目录的 `index-source.html`**——先 `web.request` 一次，
  200 就说明源码在那里。页面正文里常有一句话暗示这一关属于哪一类
  （例如「session IDs are no longer sequential」），先读那句话再决定手法。

## 源码里真正有用的东西

读源码的目的通常是拿到**判据**，页面本身不告诉你：

| 源码片段 | 说明 |
| --- | --- |
| `include("includes/secret.inc")` | 还有个文件要读，`$secret` 常在里面 |
| `if($_POST['submit'] && $_POST['secret']==$secret)` | 提交字段名与提交方式 |
| `setcookie("loggedin","1")` | Cookie 名与值 |
| `preg_match('/[;|&]/', $key)` | 被过滤的字符集合——这是要绕过的对象 |
| `passthru("grep -i $key dictionary.txt")` | 输入被拼进了 shell 命令 |
| `<form action="index.php" method="POST">` | 字段名、提交目标 |

## 注意

- 页面提示「用 submit 提交 secret」时，`$secret` 的值**不是**口令，
  它是让你通过这一关的凭据；页面回的那句
  *Access granted. The password for natasN is XXXXX* 里的 XXXXX 才是答案。
- 注释里的路径（`/etc/natas_webpass/natasN`、`includes/secret.inc`）就是下一步要取的东西。
