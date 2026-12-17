---
source: "自动经验沉淀"
version: "1.0"
category: misc
scene: workflow
generated_by: "ctf-harness experience promote"
---

# 场景经验：workflow

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：flag artifact artifact_ref candidate exec keyword limit offset print read request sandbox submit token_budget_exhausted web welcome 一产 一值 一参 一条 一次 主函 举批 产物

## L-77a874e9fa97

- 线索（可观察）：artifact.read 指定 offset/limit 返回空或片段不完整
- 经验：按偏移切片读取容易漏掉关键内容，直接按关键字检索更省请求
- 下一步（可执行）：改用 artifact.read(artifact_ref=..., keyword=FLAG) 或关键字 Welcome 定位命中行，再提交 candidate.submit
- 类型：工作流
- 支持：2 个独立题目
- 置信度：0.80
- 版本：v1
- 检索词：artifact artifact_ref candidate flag keyword limit offset read submit welcome 位命 偏移 关键 再提 切片 取容

## L-62fbd3605bf5

- 线索（可观察）：多次 web.request 观察完全相同（重复 2 次以上）且大量重复读取同一产物，最终 token_budget_exhausted 仍无 flag
- 经验：重复请求同一参数值和逐条探测是低收益循环，应把枚举批量放进一次脚本并聚焦一条攻击链
- 下一步（可执行）：用 sandbox.exec 一次性批量请求候选路径/参数并打印状态码与长度，脚本末尾显式调用主函数并 print，避免对同一值重复请求
- 类型：工作流
- 支持：2 个独立题目
- 置信度：0.85
- 版本：v1
- 检索词：exec flag print request sandbox token_budget_exhausted web 一产 一值 一参 一条 一次 主函 举批 产物 仍无

