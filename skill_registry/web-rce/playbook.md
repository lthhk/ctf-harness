# web-rce playbook

## Problem
在授权靶场中确认命令拼接点，用无害探针取得最小证据。

## 何时使用（触发）

- 功能像 `ping`、`nslookup`、`curl`、图片转换、压缩/解压、导出、备份、`system` 诊断。
- 输入被拼进命令并返回输出，或页面出现命令执行报错。
- 题目出现“命令执行、命令注入、RCE、回显、盲执行”等描述。

不用于：SSTI 的模板表达式（`web-ssti`）；文件包含（`web-lfi`）；普通 SQL 报错（`web-sqli`）。

## IF / THEN 规则

| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| 正常参数返回命令结果 | 可能有拼接 | 先记录基线，再用无害 `id`/`hostname` 探针 |
| `;`/`|`/`&&`/`$()` 后出现新输出 | 命令拼接成立 | 只执行只读命令取证据 |
| 输出被 HTML 编码 | 仍可能是命令输出 | 解码后再判断，不要当失败 |
| 无回显但固定延迟出现 | 盲命令执行迹象 | 用 `sleep 3` 对比基线，重复一次 |
| 所有分隔符都返回同一错误 | 输入未进入命令或被过滤 | 停止本技能，回 `web-recon` 找入口 |
| 连续两次响应相同 | 无新证据 | 换分隔符/编码或停止 |
| 输出出现 `truncated=True` / `truncation_hint:` | 当前只是前缀，不是完整结果 | 用 `artifact.read(keyword=...)` 或切片定位；否则改命令只打印状态码、长度和命中行 |
| 目标命令/子进程很快超时 | 单次执行窗口有限 | 拆成小步，避免把大段脚本塞进一个参数；每步只验证一个假设 |

## Procedure
- 确认命令拼接输入点：先发正常值，记录基线响应。
- 用无害探针（`id`、`whoami`、`hostname`）验证回显；一次只改一个分隔符。
- 无回显时用固定延迟（如 `sleep 3`）做时间对照，重复一次排除网络抖动。
- 只读取任务要求的证据；不做删除、清库、DoS、写计划任务、持久化。
- 记录完整请求、状态码、关键输出/时间差。

## 输出截断与内网 pivot

- 看到 `truncated=True` 或 `truncation_hint:` 时，不要把截断片段当完整 JSON/HTML/命令输出；
  先按 artifact 引用用 `artifact.read(keyword=...)`、`offset/limit` 或 `byte_range` 取需要的段落。
- 如果 artifact 也只保存了前缀，或结果来自目标上的短超时命令：改成只打印状态码、长度、去重摘要或命中行，再跑一次窄命令。
- 命令注入入口若子进程超时很短，不要在 URL 参数里塞几 KB 的内联脚本；拆成小步，优先只读探针。
- 进入内网后先读当前响应、HTML 注释、静态 JS、OpenAPI、错误消息和已出现的服务名/端口，再决定是否做小范围探测。
- 不要先扫整个 `/24` 或 `1-65535` 全端口；连续两批探测没有新增信息就停止扩大范围，回到已知服务和业务端点。

## PHP 代码执行分支（当输入进入 PHP 层而不是 shell）

若目标把输入交给 `eval`、`system`、`exec`、`shell_exec`、`assert`、`preg_replace`（带 `/e` 修饰符）、`create_function`、回调参数（如 `array_map`/`usort` 的回调），这是 **PHP 代码执行**，不是 shell 命令注入：

| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| 参数进入 `eval`/`assert` 类函数 | PHP 代码执行 | 用 `phpinfo()` 之类只读调用确认可执行，再取题目要求的证据 |
| 参数进入 `preg_replace` 且带 `/e` | PHP 代码执行 | 同上，注意 `/e` 已在新版本移除 |
| 参数作为回调函数名 | 可调用链 | 验证是否可调用内置函数 |
| 响应里出现 PHP 警告/致命错误 | 输入到达 PHP 层 | 从错误信息里读出路径、函数名、内核版本等线索 |

区分方法：分隔符 `;` `|` `&&` `$()` 全部无效但 PHP 报错变化，说明走的是 PHP 代码执行分支，此时换 PHP 语法（`phpinfo()`、`var_dump()`）而不是继续试 shell 分隔符。

## 没有回显时：把结果写回 web 目录

命令注入的目标常常不是「打印」，而是**写文件**：注入一条命令把结果写进
Web 能访问的目录，再用一次普通请求把它读回来。

```
ip_address=127.0.0.1; cat /FLAG.txt > static/flag.txt
```

**一次请求就要写完**：`cat` 的输出只进服务器终端，不会落到 web 目录；
分成两次发（先 `cat /FLAG.txt` 再去读 `/static/flag.txt`）是拿不到内容的。

然后 `GET /static/flag.txt` 就能拿到内容。目录名从页面引用的静态资源推
（页面里是 `/static/xxx` 就写 `static/xxx`，相对路径通常就是应用的工作目录）。
找不到 flag 文件时先定位：
`find / -maxdepth 3 -iname "flag*" -type f > static/found.txt`。

## 停止 / 切换
- 取得任务所需证据 → 提取候选并提交。
- 无回显、无时间差、错误无差异 → 换入口或技能。
- 需要破坏性命令/横向移动 → 停止，只汇报已验证的拼接点。

## Common traps
- 不要把所有输入都当命令注入。
- 命令输出可能被 HTML 编码或截断。
- 截断输出不能当作完整结果；先按关键字读取或缩小输出。
- 不要把大段脚本塞进有短超时的目标命令参数。
- 内网服务返回 401/403 时先保留响应头/正文并按认证授权边界诊断，不要继续盲试载荷。
- 避免 `rm`、`DROP`、`shutdown` 等破坏性操作。

## 每轮只做一个动作
每一轮只输出一个工具调用，不要写说明文字或总结；结论写进工具参数或证据里。

## Evidence rules
- Every conclusion must reference an HTTP response, Artifact, or deterministic recon fact.
- Do not treat model text as verified evidence.
- Stop and replan after two identical failed actions.
