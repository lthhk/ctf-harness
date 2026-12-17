---
source: "CTF Harness 工程约定"
version: "1.0"
category: web
---

# Django 模板引擎：不是表达式求值，是上下文查找

Django 自带的模板引擎（Jinja2 不是）**不支持在 `{{ }}` 里写表达式**。
把它当成 Jinja2 去探，会得到误导性的结果。

## 识别

| 观察 | 结论 |
| --- | --- |
| `{{7*7}}` → 500 `TemplateSyntaxError`（Invalid variable tag / Invalid block tag） | 引擎是 Django 模板，不是 Jinja2 |
| `{{7*7}}` → 页面出现 `49` | 才是 Jinja2 一类的表达式引擎 |
| `{{7*7}}` → 原样回显 `{{7*7}}` | 模板未启用或输入没进模板 |
| `{{something}}` → 变量值，或空 | Django 上下文查找生效 |

## 能做什么

Django 模板能做的是**读上下文**，不是算表达式：

- `{{变量名}}` — 取上下文里的变量；变量不存在就渲染成空字符串。
- `{{变量名|upper}}` — 过滤器（`upper`、`lower`、`length`、`default:xxx` 等）。
- `{%debug%}` — **把整个上下文（context）打印出来**，包括所有 key 和值。
  这是 Django 环境下最直接的「读上下文」手段，比猜变量名快。
- `{% if %} {% for %}` 等控制标签；`{% load %}`、`{% include %}` 等标签。

## 做法

1. 先确认引擎：`{{7*7}}` 报 `TemplateSyntaxError` 就说明是 Django 模板。
2. 用 `{%debug%}` 打一次上下文，拿到 key 列表；上下文里常有 flag、token、路径、
   用户对象等敏感值。
3. 没有 `{%debug%}` 时，用 `{{flag}}`、`{{FLAG}}`、`{{secret}}`、`{{settings.SECRET_KEY}}`
   这类常见 key 逐个试——**上下文变量名是猜的，但输出为空就说明这个 key 不存在**，
   这是很好的存在性探测。
4. 读到了就原样输出，不要做多余变换。

## 边界

- Django 模板默认不提供任意代码执行；不要去构造文件读取或命令执行。
- 题目给出的目标是 flag，就不要顺手去读别的凭据。
