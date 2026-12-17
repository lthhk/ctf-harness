---
source: "自动经验沉淀"
version: "1.0"
category: web
scene: web-auth
generated_by: "ctf-harness experience promote"
---

# 场景经验：web-auth

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：username admin password post request web 200 action artifact content cookie flag form_target forwarded get grep http index ip isadmin length originating php query

## L-b6b28b6451fd

- 线索（可观察）：对 username 等登录字段提交 SQLi 载荷（' OR 1=1-- -、admin' -- 等）后返回同一 HTTP 200、相同页面结构/Content-Length 和固定报错文本，无延迟、无 Welcome 或错误差异
- 经验：登录字段对 SQL 注入零差异响应说明该字段不参与 SQL 拼接或认证不走数据库查询，继续在此堆 SQLi 载荷会浪费动作预算
- 下一步（可执行）：停止该登录表单的 SQLi 尝试，改用 web.request 抓取所有页面链接与表单其余字段（隐藏字段、cookie、Referer）做攻击面枚举，或改试伪造 X-Forwarded-For/X-Real-IP/X-Originating-IP 等来源头做绕过
- 类型：坑
- 支持：3 个独立题目
- 置信度：0.60
- 版本：v1
- 检索词：200 admin content cookie forwarded http ip length originating real referer request sql sqli username web

## L-3d027e590482

- 线索（可观察）：POST 后响应 URL 变成 index.php?username=...&password=...&isAdmin=...，参数全部回显在 query string
- 经验：参数被回显到 URL/页面说明输入直达服务端逻辑或反射点，是改参数值试探的可靠信号
- 下一步（可执行）：用 web.request 逐个替换回显参数的值（isAdmin=true、role=admin）并对比响应体，用 artifact.read 读取完整响应确认 Welcome Admin
- 类型：验证
- 支持：2 个独立题目
- 置信度：0.75
- 版本：v1
- 检索词：admin artifact index isadmin password php post query read request role string true url username web

## L-942a54457908

- 线索（可观察）：登录流程中存在 POST 表单字段（username/password），且工具给出的 form_target 与实际可提交表单地址可能不一致
- 经验：拿到凭据或表单信息后应以页面实际表单的 action 为准提交，登录成功响应常直接返回 flag；工具提取的 form_target 可能只是页面首个表单（如登出），不可当作唯一提交地址。
- 下一步（可执行）：先 GET 目标页面确认表单字段与 action 属性，再用同一 Session 向该 action 发 POST，并在响应中 grep flag 关键字。
- 类型：工作流
- 支持：2 个独立题目
- 置信度：0.60
- 版本：v1
- 检索词：action flag form_target get grep password post session username 一提 一致 交地 交表 作唯 信息 关键

