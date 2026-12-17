---
source: "harness 自建（Natas 来源校验关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：来源校验（Referer）

## 一句话做法（natas referer 来源校验）

页面说「You are visiting from "" while authorized users should come only from "http://..."」
→ 判据在请求头 `Referer` 上，把那个地址**原样**带上：

```python
headers={"Referer": "http://natas5.natas.labs.overthewire.org/"}
```

检索词：natas referer 来源校验 header


## 识别

页面原话：

```
Access disallowed. You are visiting from "" while authorized users should come only from
"http://natas5.natas.labs.overthewire.org/" Refresh page
```

括号里的那个地址就是它认的来源。注意它写的是**下一关**的域名，
不是当前关的。

## 做法

在请求头里加 `Referer`：

```
web.request(url="http://natas4.natas.labs.overthewire.org/", headers={"Referer": "http://natas5.natas.labs.overthewire.org/"})
```

页面再回 *Access granted. The password for natasN is XXXXX* 时，
那一行里的 XXXXX 就是答案。

## 容易踩的坑

- 值必须**原样**照抄页面里的字符串，末尾的 `/` 常常也要带上；
- 只加一个 Referer 不够时再试 `Referer` + 其它头一起带；
- 有的关卡校验的是**上一层**关卡的地址，按页面写的抄。
