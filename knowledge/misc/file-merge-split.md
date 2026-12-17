---
source: "docs/knowledge/17.Misc-文件识别、合并和分离.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# 文件识别、合并与分离（Misc）

附件看起来平平无奇，实际可能是**多个文件合并**或**一个文件被切开**。对附件本身下不了手时，先确认它是不是复合结构。

## 第一步：识别真实类型

```bash
file ATTACH                 # 看真实类型，无后缀文件尤其有用
xxd -l 64 ATTACH            # 看文件头魔数
xxd ATTACH | tail           # 看文件尾魔数
strings -n 6 ATTACH | head -50
```

常见头尾：

| 类型 | 头 | 尾 |
| --- | --- | --- |
| ZIP | `50 4B 03 04` | `50 4B 05 06` |
| RAR | `52 61 72 21 1A 07 00` | `C4 3D 7B 00 40 07 00` |
| JPG | `FF D8 FF` | `FF D9` |
| PNG | `89 50 4E 47` | `00 00 49 45 4E 44 AE 42 60 82` |
| GIF | `47 49 46 38` | `3B` |
| PDF | `%PDF` | `%%EOF` |

无后缀文件必须靠头尾判定，不要信扩展名。

## 合并

按**从左到右**顺序拼接，顺序错了内容就废了：

```bash
cat test1 test2 test3 > book            # Linux
copy /B test1.txt+test2.txt+book.txt    # Windows
```

拼接前先用 `file`/`xxd` 确认每个片段的边界与先后。

## 分离

### binwalk（首选）

```bash
binwalk ATTACH             # 扫描所有可识别文件类型与偏移
binwalk -e ATTACH          # 提取，生成 extracted/ 目录
```

提取结果必须**重新 `file` + `binwalk`**，因为可能还有第二层。

### foremost（按类型恢复）

```bash
foremost ATTACH -o outdir
foremost -t jpeg,pdf ATTACH -o outdir   # 指定类型
foremost -q ATTACH -o outdir            # 512 字节边界快速模式
```

常用参数：`-t` 指定类型、`-a` 写入所有文件头（不校验错误，损坏文件）、`-i` 输入文件、`-o` 输出目录、`-c` 配置文件、`-v` 详细模式。

### dd（已知偏移时最精确）

```bash
dd if=ATTACH bs=1 skip=<偏移字节数> of=out.bin
```

参数：`if` 输入、`of` 输出、`bs` 块大小、`skip` 跳过的块数（配合 `bs=1` 即字节）。

## 工作纪律

1. 先记录文件真实大小与头尾，再决定工具；
2. 任何分离/合并都**先复制副本**，原附件保持不动；
3. 分离出的每个文件都要独立 `file` 判定，不能只看第一个；
4. 记录每次分离的偏移量与产出文件哈希，便于复核。

## 停止条件

- `file` + `xxd` 头尾 + `strings` 都没有线索 → 停止，汇报类型/大小/头尾；
- 提取结果里没有可用信息 → 停止，汇报偏移与提取物类型，不要盲试更多偏移。

参考：CTFer 成长之路-Nu1L 战队-Misc 部分。
