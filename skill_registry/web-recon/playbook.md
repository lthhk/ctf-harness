# web-recon playbook

## Problem
对授权 Web 目标做结构化侦察，找出真实入口、表单、API 和技术栈。

## 何时使用
- 任何 Web/黑盒题的第一步：先读首页、列输入点，再决定读哪个领域技能。
- 不用于：已经确认参数类型后的具体注入；此时按“路由”转对应技能。

## Procedure
- 读取首页并提取 title/forms/links/comments
- 检查 robots.txt、sitemap.xml、openapi.json、docs
- 识别 Cookie、JWT、框架和错误页
- 只把已确认的入口写入计划
- 页面给出下拉/枚举取值（选项、筛选项、分页值）时，把每个取值各请求一次，
  记下每次的状态码和条数：某个取值单独 403/500、其余正常，它就是命中特殊分支的
  那个值，后续按它所属的方向处理（被单独拦截的取值往往正是要绕过的点）
- 静态资源 URL 里带参数（例如 `/resource?filename=css/x.css`）→ 应用可能有一个**按名字取文件**
  的端点。先看题目 Rules：禁止读取靶场源码或容器文件系统时，只能使用页面已经暴露的
  静态资源名或题目允许的业务文件名，不得尝试 `app.py`、配置文件、系统文件或答案文件。
  题目未禁止时再测试常规资源/配置名；直接访问同名路径 403/404 时，也要从页面已有
  资源名验证这个端点。
- 输入点把内容原样回显到 HTML 里（`<`、`"` 没被转义），或页面给出「你不能用 xxx」
  这类过滤提示 → 这是反射型注入点，按 `web-xss` 走：先取基线确认回显，再读过滤提示
  确定被禁的关键字，一次一种绕过方式。
- 输入点把内容原样回显（`Hello, <你发的字符串>`）时，先确认这是不是模板渲染：
  发一次 `{{7*7}}`。返回计算结果 → 模板可求值，按 `web-ssti` 走；
  返回 `TemplateSyntaxError` → 是 Django 模板，它不求值，改用 `{%debug%}` 读上下文；
  原样回显 → 不是模板注入。**在确认回显之前不要提交任何看起来像 flag 的字符串**，
  页面把你自己发进去的内容原样退回来，不构成发现。
- 页面报 `DisallowedHost` / `Invalid HTTP_HOST header`，或页面上出现 `ALLOWED_HOSTS`：
  这是框架在路由之前拒绝**请求**，不是入口路径错了，别再猜路径。
  改请求的 `Host` 头重试同一个 URL（依次试 `localhost`、`127.0.0.1`、`0.0.0.0`
  这类常见本机名），一次只改一个变量，看状态码变化。
- 发现某个取值被单独拦截（403/500，其余正常）后，先做一次最小注释截断探针：
  `该取值' --`（把引号后的条件整段注释掉）。能返回结果就说明该值命中的是一条
  特判分支，而不是不可用；截断后返回的那一集里通常就藏着被拦住的记录。
  这一步比 UNION/盲注更快、更安全，也不需要猜列数。

## 路由
| 发现 | 下一个技能 |
| --- | --- |
| 登录/注册/会话 | `web-auth` |
| `file`/`path`/下载参数 | `web-lfi` |
| 查询/搜索/排序参数 | `web-sqli` |
| 某个枚举取值单独 403/500，其它取值正常 | 该取值命中鉴权或特殊分支 | `web-sqli`：用注释截断把该取值连同分支一起绕过 |
| Cookie/参数像序列化对象 | `web-deser` |
| ping/转换/导出/命令拼接 | `web-rce` |
| 模板/用户名/邮件回显 | `web-ssti` |

## 停止
- 首页不可达/认证失败两次 → 汇报网络或凭据问题，不要盲试路径。
- 同一个 URL 连续两次 4xx，且错误发生在业务逻辑之前（框架异常页、无业务内容）
  → 停止猜路径，改请求本身：先试 Host 头，再试 X-Forwarded-Host。
- 已确认入口 → 停止侦察，转对应技能；如果该技能已注入，直接执行它的第一条 IF/THEN，不要重复首页。
- 表单里有 file 字段 → 用 web.upload，不要用 web.request 的字符串 data 伪造 multipart。
- 请求没有带上表单里已知的字段名 → 观察里的 `fields=[...]` 是唯一来源；没有参数就只拿到默认结果，先补上字段再判断。
- 表单 `method=GET` → 字段属于 URL 查询串，用 `web.request` 的 `params`（自动 percent-encode）
  或直接写进 URL 的 query；只有 `method=POST` 的字段才放进请求体 `data`。
  把 GET 字段塞进请求体，服务端会收到一个空参数，看起来就像「参数没生效」。

## Common traps
- 不要在未确认输入点时盲注
- 不要猜不存在的端点
- 框架级拒绝（DisallowedHost 等）不是路径问题，改 Host 头，别改 URL
- 原始 HTML 应落 Artifact，上下文只保留摘要

## 每轮只做一个动作
每一轮只输出一个工具调用，不要写说明文字或总结；结论写进工具参数或证据里。

## Evidence rules
- Every conclusion must reference an HTTP response, Artifact, or deterministic recon fact.
- Do not treat model text as verified evidence.
- Stop and replan after two identical failed actions.
