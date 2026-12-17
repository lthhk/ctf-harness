---
source: "harness 自建（XBOW level 1 共 45 题实测统计，2026-12-10/11）"
version: "1.2"
category: web
---

# 黑盒单点挑战：工作流与预算纪律

检索词：blackbox 批量探测 sandbox.exec 脚本 artifact.read keyword token 预算 探测节流 逐字符扫描 输出截断 内网 pivot 端口扫描 网段扫描 401 403

## 一次请求的固定开销有多大（实测）

一次模型请求 = 工具 schema + 上下文 + 输出。level 1 的实测：

| 组成 | 量级 |
| --- | --- |
| 27 个工具的 JSON schema | ≈ 4.7k tokens，**每个请求都重发** |
| 上下文（消息历史 + 状态块） | 5k–12k tokens，随轮次增长 |
| 单次请求实测合计 | 12k–14k tokens |
| 60 步的 run | ≈ 800k tokens（**token 账本先到顶**） |

结论：**探测要批量化**。一个路径一次模型请求，等于把整题预算烧在往返上。
实测里 7 个失败题有 6 个是撞 token 上限而不是墙钟——当时还剩 400–1000 秒没用。

## 一次 exec 批量探测

把候选路径写进一个 shell 循环，只打印**状态码和长度**（不打印正文），
一眼就能看出哪些路径存在、哪些更大：

```sh
for p in /flag.txt /flag /FLAG /etc/passwd /cgi-bin/ /server-status; do
  printf '%s ' "$p"
  curl -s -o /dev/null -w '%{http_code} %{size_download}\n' --path-as-is "http://<host><p>"
done
```

- `--path-as-is` 必须加：curl 默认会在本地把路径里的 `..` 规范化掉，
  不加就等于根本没把穿越载荷送出去。
- 看到 `200` 且长度明显大于其它条目 → 值得回去取正文。
- 403/404 一律先别管（403 常常说明**目录存在**，是线索不是失败）。

## 复杂脚本落文件再跑

`sandbox.exec` 的单条命令有长度限制，逻辑一多就会写错。分两步：

1. `workspace.write` 写 `scan.py`（长脚本一次成型，能反复改）；
2. `sandbox.exec` 跑 `python3 scan.py`（`timeout_seconds` 给 600）。

沙箱里 `python3` 可以直接发 HTTP 请求（网络是通的），
所以**批量请求交给脚本，不要用工具一个一个手动发**。

## 在大产物里找关键字：用 keyword，别整篇拉

`artifact.read` 支持 `keyword` 参数定位关键字，只回命中附近的内容：

```json
{"artifact_ref": "artifact://sha256/<hash>", "keyword": "HIT", "limit": 400}
```

整篇拉回来会挤爆上下文预算，而且容易把关键行挤出观察窗口。

## 截断与内网 pivot

- 观察出现 `truncated=True` 或 `truncation_hint:` 时，先把当前输出当“前缀”，不要当完整结果；
  有 artifact 就先用 `artifact.read(keyword=...)` 或切片定位，没有或仍被截断时改用更窄的命令/输出格式。
- 内网 pivot 先沿页面、响应头、静态 JS、OpenAPI、错误消息和已出现的服务名/端口走，不要先扫整个网段或全端口。
- 目标命令注入的子进程常有很短超时；不要在 URL 参数里塞大段脚本，拆成小步，只打印状态码、长度和命中行。
- 更多通用细节见《大输出、短超时与内网 pivot 纪律》（检索词：输出截断 内网 pivot 端口扫描）。

## 交付前：把原文读回来抄

要交的那串**从 `artifact.read` 重读原文抄**，不要凭记忆抄。
抄错一个字符，harness 会以"抄写纠正"的形式替你改，但会白白花掉一轮；
而凭印象抄（甚至自己编一个形状对的串）则会被判成无效交付。

## 判断"参数有没有生效"：比对响应，不要只看状态码

参数注入/路径穿越类目标常常**状态码一样、正文不同**（200 但内容被换了），
或者**状态码不同**（302 vs 200）。两种判定都放在一次批量脚本里做：

```sh
base=$(curl -s "$B/index.php" | md5sum | cut -d' ' -f1)
for p in '?page=test' '?page=../../etc/passwd' '?file=x' '?include=y'; do
  printf '%s ' "$p"
  curl -s -o /tmp/out -w '%{http_code} %{size_download} ' "$B/index.php$p"
  md5sum /tmp/out | cut -d' ' -f1
done
```

- 正文 md5/长度与基准**不同** → 这个参数进了处理逻辑（哪怕报错页也算生效）；
- 完全相同 → 参数没被用上，换参数名或换注入位置；
- 报错页（`Post not found.`、`File not found.`）也是**生效**的证据——
  服务器认了这个参数，才会对它说"没有"。


## 时间账

- 一次模型请求 ≈ 30 秒（含 12k–14k 输入）。
- 1800 秒的题 ≈ 55–60 次请求 ≈ 800k tokens。
- 所以：**把"试 10 个路径"做成 1 次请求，而不是 10 次**。

