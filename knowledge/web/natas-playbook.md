---
source: "harness 自建（Natas 关卡形态归纳，用于训练指引阶段一）"
version: "1.0"
category: web
---

# Natas 关卡的通用形态
检索词：natas 关卡 形态 playbook basic cookie 源码 include referer 目录 编码


Natas 每一关是一个独立的 Web 小应用，口令即下一关的登录口令。
下面是把关卡归类后的通用打法表：**每一关先读页面与源码，再按下面的形态对号入座**。

## 1. HTTP Basic 认证

站点直接回 `401` 并带 `WWW-Authenticate: Basic`。

- `web.request` 用 `basic_auth` 参数传 `{"username","password"}`，**不要自己拼 Authorization 头**
  （Base64 手拼错一个字符就全是 401，而 401 看起来像目标在拒绝你）。
- `web.login` / `web.default_login` 在 Basic 站点上会自动改用这种方式。

## 2. 「页面说你没登录」→ 试 Cookie

页面文案形如 *Access disallowed. You are not logged in*，但没有登录表单——
说明判据在 Cookie 里。常见 Cookie 名：`loggedin`、`login`、`authorized`、`auth`、`isadmin`，
值一般是 `1`/`true`。用 `web.request` 的 `headers` 带 `Cookie: <name>=1` 再取一次页面。

⚠️ 上面那张名字表只是**候选**。真实名字要从源码里的 `setcookie(...)`、响应头的 `Set-Cookie`、
或页面顶部脚本里读出来——**别靠猜**，猜错会一直 200 但页面不变。
观察里的 `cookie_hint` 会提醒这一点。

## 3. 「View sourcecode」→ 读源码

页面里常有 `View sourcecode` 链接（形如 `index-source.html`）。源码会给出：

- 真正的判据（Cookie 名、参数名、比较的字符串）；
- `include`/`require` 的文件路径（如 `includes/secret.inc`）——里面常是 `$secret = "..."`；
- 参数名（如 `$_POST['secret']`、`$_GET['password']`）与提交方式。

## 4. 读到 secret 之后按源码提交

源码说 `if(array_key_exists("submit", $_POST))`，就意味着要 POST：
`submit=1` 与 `secret=<读到的值>`（字段名照抄源码里的 `$_POST['...']`）。只 GET 参数往往不生效。

**注意**：`$secret = "FOEIU..."` 这种值本身**不是**口令，它是让你通过这一关的凭据。
把它按源码说的方式提交（POST `submit` + `secret`），页面才会回
*Access granted. The password for natasN is XXXXX*——**那一行里的 XXXXX 才是答案**。
把 `$secret` 的值直接提交一定不对。

## 5. Referer / 来源校验

页面说 *You are visiting from "" while authorized users should come only from "http://..."*：
加 `Referer: <那个地址>` 头即可（该地址常是下一关的域名）。

## 6. 隐藏文件与目录

- `robots.txt` 里的 `Disallow: /xxx/` 直接就是入口；
- 页面里 `src="files/xxx.png"` 这类相对路径，提示同目录下有可列目录的子目录（试 `/files/`）；
- 目录列表（Apache `Index of /files`）里常有 `users.txt` 之类的文件。

## 7. 编码混淆

源码或响应里出现 `%3C`/`&lt;`/`base64`/一串 hex 之类：按页面提示做一次解码即可。
更常见的「存的是变换后的值」怎么倒着算，见知识库《Natas：编码混淆关卡（把变换倒过来算）》。

## 8. 目录遍历 / 包含

`?page=`、`?file=`、`?lang=` 之类参数把输入拼进文件路径：试 `../../etc/passwd` 与
`php://filter/convert.base64-encode/resource=index.php` 读源码。**读源码往往比读输出更有用。**

两个让这件事变简单的细节：

- **PHP 报错会给出脚本的绝对路径**（`in /var/www/natas/natas7/index.php on line 21`），
  拿它算出当前目录，再数几层 `../` 能到 `/`——目标文件通常在 `/etc/...` 下。
- **页面注释里的 hint 常直接点名文件**，例如
  `<!-- hint: password for webuser natas8 is in /etc/natas_webpass/natas8 -->`：
  注释里的路径就是目标，用同一个包含参数去读它。

## 9. 通用纪律

- 口令就是下一关的登录口令：**拿到它就等于通关**，直接原样输出；
- 不要把「访问本关用的口令」当成答案——那是目标给你的，不是目标产生的；
- 答案通常出现在某个**响应正文**里（"Access granted. The password for natasN is ..."）。
