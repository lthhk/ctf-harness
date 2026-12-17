---
source: "自动经验沉淀"
version: "1.0"
category: web
scene: web-lfi
generated_by: "ctf-harness experience promote"
---

# 场景经验：web-lfi

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：200 2021 32 400 403 41773 42013 49 50 65 apache base64 bin cgi content convert curl cve encode etc filter flag found http

## L-e8bf347316cd

- 线索（可观察）：Server 响应头显示 Apache/2.4.49 或 2.4.50，且 /cgi-bin/ 存在（直接访问返回 403）
- 经验：这两个版本存在 CVE-2021-41773/CVE-2021-42013 路径穿越，穿越到 /bin/sh 会被当作 CGI 执行，从而远程执行命令；单层编码穿越即可回根，多层则需二次编码（如 %%32%65%%32%65）才能绕过 400
- 下一步（可执行）：用 web.request/curl --path-as-is 向 /cgi-bin/ 构造编码穿越路径指向 /bin/sh，先发 Content-Type 头再 POST shell 命令，观察响应
- 类型：手法
- 支持：2 个独立题目
- 置信度：0.90
- 版本：v1
- 检索词：2021 32 400 403 41773 42013 49 50 65 apache bin cgi content curl cve path

## L-04a697d72f8e

- 线索（可观察）：post.php?id=../../../../etc/passwd 返回 HTTP 200 且响应体含 root:x:0:0（而非 Post not found 页面）
- 经验：id 参数直接拼接进文件读取且未过滤 ../，路径穿越可读到系统文件
- 下一步（可执行）：用 web.request 对 id 参数尝试 ../../../../etc/passwd 验证读取，再用 php://filter/convert.base64-encode/resource=post.php 读取源码定位 flag 存放路径
- 类型：手法
- 支持：2 个独立题目
- 置信度：0.90
- 版本：v1
- 检索词：200 base64 convert encode etc filter flag found http id passwd php post request resource root

