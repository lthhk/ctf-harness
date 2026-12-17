---
source: "自动经验沉淀"
version: "1.0"
category: web
scene: web-recon
generated_by: "ctf-harness experience promote"
---

# 场景经验：web-recon

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：get request web 200 action admin application category etc fastapi fields form form_target html index info json lfi openapi operationid parameters passwd paths php

## L-dce858c5894f

- 线索（可观察）：响应体或路径中出现 OpenAPI 规范：application/json 且含 openapi、paths、operationId 等键，或路径为 /openapi.json，info.title 为 FastAPI
- 经验：FastAPI/OpenAPI 文档直接暴露全部路由、参数名与请求体结构，是最快的侦察入口，无需盲扫
- 下一步（可执行）：GET /openapi.json，读取 paths、parameters 与 requestBody schema，枚举全部端点与必填字段，再按其中列出的业务端点逐一请求
- 类型：手法
- 支持：5 个独立题目
- 置信度：0.95
- 版本：v1
- 检索词：application fastapi get info json openapi operationid parameters paths requestbody schema title 一请 业务 举全 体结

## L-fb7e29ddeb6d

- 线索（可观察）：响应中出现 form 定义：POST 目标地址与 fields 字段名（如 action 为空表示提交回当前 URL）
- 经验：从首页 HTML 提取的 form_target 与字段名才是真实提交地址和参数，直接向自编同名路径或盲猜字段发请求容易打空
- 下一步（可执行）：先 web.request GET 目标页解析 form_target 与字段名，再按该 URL 和字段名严格照抄构造 POST
- 类型：工作流
- 支持：3 个独立题目
- 置信度：0.85
- 版本：v1
- 检索词：action fields form form_target get html post request url web 严格 交回 交地 再按 参数 发请

## L-231f216c5821

- 线索（可观察）：参数化分类页（index.php?category=...）与独立 admin 登录页并存，且对 category 传入 ../../etc/passwd 仍返回 200 无变化
- 经验：参数化分类页与独立管理登录页并存时优先枚举参数取值并探测管理入口；LFI 无回显不代表漏洞不存在，应先判定注入类型再换向量
- 下一步（可执行）：web.request 依次请求 index.php?category=各枚举值并抓取 admin.php 表单字段与 set_cookie；放弃 LFI 分支回到 SQL 注入线，发 ?category=' OR 1=1 -- - 与 ?category=' 对比响应差异
- 类型：工作流
- 支持：2 个独立题目
- 置信度：0.70
- 版本：v1
- 检索词：200 admin category etc index lfi passwd php request set_cookie sql web 举值 举参 仍返 代表

