---
source: "自动经验沉淀"
version: "1.0"
category: web
scene: web-sqli
generated_by: "ctf-harness experience promote"
---

# 场景经验：web-sqli

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：200 403 errors graphql job_type jobtype message post private request web 举参 传参 值返 值鉴 入值

## L-76537972b4fe

- 线索（可观察）：POST/GraphQL 请求中某枚举参数（如 job_type/jobType）取被拒值（如 private）时返回 403 或 errors.message 提示按字面值鉴权拒绝，而相邻合法值返回 200 数据，且服务端模板显示参数被直接拼进查询字符串
- 经验：服务端把参数拼进查询/GraphQL 字符串而非参数化或变量传参，可在该参数中注入引号闭合加注释截断，绕过基于参数值的鉴权分支
- 下一步（可执行）：用 web.request 向原查询端点发送注入值（如 private' -- 或 "' OR 1=1 --"），观察是否返回原本被拒的记录
- 类型：手法
- 支持：2 个独立题目
- 置信度：0.85
- 版本：v1
- 检索词：200 403 errors graphql job_type jobtype message post private request web 举参 传参 值返 值鉴 入值

