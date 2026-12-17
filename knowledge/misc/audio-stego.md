---
source: "docs/knowledge/20.Misc-音频隐写.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# 音频隐写（Misc）

音频题几乎都是隐写，四条主线：**MP3 隐写**、**LSB 隐写**、**波形隐写**、**频谱隐写**。

## 先做通用检查

```bash
file AUDIO
strings -n 6 AUDIO | head -50
binwalk AUDIO          # 看是否套了其他文件
```

## MP3 隐写

主流工具 MP3Stego：数据先压缩、加密，再嵌入 MP3 比特流。

```bash
encode -E hidden.txt -P pass cover.wav stego.mp3     # 嵌入
decode -X -P pass stego.mp3                          # 提取
```

密码通常由题目给出，没有密码不要盲试。

## 波形隐写

波形异常时用 Audacity / Adobe Audition 观察波形规律，把波形映射成 0/1 串，再按 8 位拼字符。

方法：
1. 找异常段（突变、规律方波、明显的双声道差异）；
2. 把该段采样按阈值映射成 0/1；
3. 分组转 ASCII，校验是否为可打印文本。

## 频谱隐写

把字符串藏在频谱里，通常听感是**杂音或刺耳**。

```bash
sox input.wav -n spectrogram -o spec.png
ffmpeg -i input.wav -lavfi showspectrumpic=s=1280x720 spec.png
```

看到字符/图案后再反推频率点，映射回字符。

## LSB 音频隐写

与图片 LSB 同理，工具：SilentEye（跨平台，支持插件式隐写算法）。

## 纪律

1. 先确认格式与时长（`file`、`soxi`、`ffprobe`），再选手段；
2. 波形/频谱/LSB 三条线都要覆盖，不要只做一条就下结论；
3. 频率→字符的映射规则必须来自题目或可验证的重复结构，不能凭空假设；
4. 双声道、位深、采样率都要检查，不要只看波形图。

## 停止条件

- 波形、频谱、LSB、附加数据都查过仍无结果 → 汇报已检查的维度与格式。

参考：CTFer 成长之路-Nu1L 战队-Misc 部分。
