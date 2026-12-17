---
source: "自动经验沉淀"
version: "1.0"
category: web
scene: web-xss
generated_by: "ctf-harness experience promote"
---

# 场景经验：web-xss

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：alert correct error_circle flag html post request script solution target web xss 义直 交含 体确 再读

## L-b3993687309e

- 线索（可观察）：表单 POST 字段提交后输入被原样回显到 HTML 中，页面出现判定文本（error_circle/Correct）或 flag
- 经验：表单 POST 字段若对输入不做转义直接反射进 HTML，就存在反射型 XSS 机会，提交含 alert 的载荷即可触发判定。
- 下一步（可执行）：用 web.request 向该表单 target 以 POST 提交 solution 字段为 <script>alert('XSS')</script>（或闭合上下文的 ""><script>alert("XSS")</script>），再读取响应体确认判定文本或 flag。
- 类型：手法
- 支持：3 个独立题目
- 置信度：0.95
- 版本：v1
- 检索词：alert correct error_circle flag html post request script solution target web xss 义直 交含 体确 再读

