---
source: "harness 自建（Natas 目录列表与隐藏文件关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：目录列表与隐藏文件（页面空白型关卡）
检索词：natas 目录列表 index of robots 隐藏目录 静态资源


## 识别

页面正文几乎什么都没说（常见原话 *There is nothing on this page*），
但页面里**引用了同目录的静态资源**，例如：

```html
<img src="files/pixel.png">
```

资源路径里的第一段就是**目录名**（这里是 `files`）。
Apache 默认会给没有索引文件的目录生成一个索引页，于是那个目录本身就是入口。

## 目录列表

把资源所在的目录本身取回来（注意结尾要有 `/`）：

```
GET /files/
```

返回的是 *Index of /files* 的表格，列出该目录下的全部文件。
表格里的链接直接点开即可。

- 认证照旧用当前关卡的口令（Basic）。
- 列表里常见的 `*.txt`、`users.txt`、`passwd`、`credentials` 一类文本文件，
  往往是「用户名:口令」表——**下一关的账号也在里面**，那一行就是答案。

## robots.txt 与常见隐藏目录

页面空白、又没有本地静态资源时，先看 `robots.txt`：

```
GET /robots.txt
```

它的 `Disallow:` 行写的就是站点自己藏起来的目录，直接照着取：

```
Disallow: /s3cr3t/   →   GET /s3cr3t/
```

没有任何线索时，常见藏目录的名字也可以试：
`/s3cr3t/`、`/secret/`、`/secrets/`、`/hidden/`、`/backup/`、`/admin/`、
`/.git/`、`/.env/`、`/config/`、`/db/`、`/data/`、`/old/`、`/files/`。

## 判定口径

拿到文本文件后要分清**「目标给你的」**和**「目标产生的」**：

- 访问当前关卡用的口令是目标给你的，不是答案；
- 文件里 `username:password` 形式的表，其中**属于下一关账号的那一行**才是答案。
