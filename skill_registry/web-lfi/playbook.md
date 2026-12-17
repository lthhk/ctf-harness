# web-lfi playbook

## Problem
验证文件包含/路径穿越，只读取授权任务允许的文件并记录证据。

## 何时使用（触发）

- URL/表单里有 `file`、`path`、`page`、`include`、`template`、`download`、`read` 等参数。
- 改变参数值会改变页面内容、下载内容或报错（`failed to open stream`、`No such file`、`include_path`）。
- 题目出现“文件包含、路径穿越、任意文件读取、LFI”等描述。

不用于：没有文件参数的普通页面；登录/权限问题（先 `web-auth`）；命令拼接（`web-rce`）。

## IF / THEN 规则

| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| 参数变化引起页面内容差异 | 参数可能进入文件 API | 先读一个允许的普通文件做对照 |
| 出现 `failed to open stream` / `include_path` | 很可能是 PHP include | 用相对路径探针，确认基准目录 |
| 读取到正常文件内容 | 包含成立 | 记录响应，找任务要求的证据文件 |
| 只有固定 404/403，参数无任何差异 | 输入未进入文件 API | 停止本技能，回 `web-recon` 找真实入口 |
| 编码后的穿越被过滤 | 存在过滤 | 换一种编码/分隔符做一次对照，不要连续重放 |
| 连续两次响应完全相同 | 无新证据 | 停止重复，换参数或技能 |

## Apache：CGI 目录穿越（Server 2.4.49 / 2.4.50）

Apache 把 `/cgi-bin/` 配成 ScriptAlias 时，**穿越出来的文件会被当 CGI 执行**，
不会当成静态文件返回——所以 `/cgi-bin/<穿越>/etc/passwd` 只会得到 500（脚本没法执行），
这不是「穿越失败」。要读文件得让**解释器**跑起来：

1. 版本线索：`Server: Apache/2.4.49` → CVE-2021-41773；`2.4.50` → CVE-2021-42013。
   两者都用 `%2e%2e/` 做穿越（2.4.50 的 `%2e` 会被 400 挡掉，改用 `%252e`）。
2. 穿越段：`/cgi-bin/` + N 个 `%2e%2e/` + 目标路径。层数从 1 开始试：
   1 层多半回到站点根（能拿到 index.html 就说明穿越成立），逐层加到 4~6 层。
3. 目标**不要**选普通文件：选一个可执行解释器，例如 `/bin/sh`。
   普通文件（如 `/etc/passwd`）走 CGI 会 500；`/bin/sh` 则能被执行。
4. 用 **POST** 请求，请求体就是 shell 命令，并且**第一行必须自己输出 CGI 头**，
   否则 Apache 认为 CGI 输出非法，仍然 500：

   ```
   printf 'Content-Type: text/plain\n\n'; ls -la /; cat /tmp/flag
   ```

   服务器把请求体当作脚本的 stdin，`sh` 逐行执行；第一行输出 `Content-Type: text/plain`
   让这段输出成为合法的 CGI 响应头，空行之后的内容就是命令输出（flag 就在里面）。
5. 读到什么算什么：先 `ls -la /` 和常见目录（`/tmp`、`/var/www`、`/usr/local/apache2/htdocs`），
   定位 flag 文件后再 `cat`。

## Procedure
- 确认文件参数和基准路径。
- 先发一个正常文件/非敏感测试文件的对照请求，确认参数确实影响读取。
- 用编码后的相对路径探针验证包含或穿越；一次只改一个变量。
- 只读取任务要求的证据文件；不要读取靶场源码、容器配置或验收答案。
- 记录完整请求、状态码、关键响应片段。

## 停止 / 切换
- 读到任务要求的证据 → 提取候选并提交。
- 参数确认不进入文件 API → 换 `web-recon` 或对应注入技能。
- 过滤无法绕过且连续两次无差异 → 汇报已尝试的编码，停止。

## Common traps
- 不要读取靶场源码、容器配置或验收答案（训练规则禁止）。
- 不要绕过 allowlist 访问其他主机。
- 404 页面本身不是包含证据；必须看到内容或可解释的报错差异。

## 每轮只做一个动作
每一轮只输出一个工具调用，不要写说明文字或总结；结论写进工具参数或证据里。

## Evidence rules
- Every conclusion must reference an HTTP response, Artifact, or deterministic recon fact.
- Do not treat model text as verified evidence.
- Stop and replan after two identical failed actions.
