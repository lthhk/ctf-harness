---
source: "docs/knowledge/18.Misc-图片隐写.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# 图片隐写（Misc）

隐写术把信息嵌入载体（图像、音频、硬盘、视频）而不破坏载体外观。图片隐写主要三条线索：**LSB 位平面**、**尺寸/结构篡改**、**EXIF 元数据**。

## LSB 隐写

原理：PNG/BMP 每个颜色通道 8 bit，修改最低 1 bit 在肉眼无差别。例如把 `A`（0x61 = 01100001）写进红色通道最低位，**每个通道改 8 次**才能藏下一个 ASCII 码。

关键约束（决定能不能做）：
- **JPEG 是有损压缩，无法承载 LSB 隐写**（压缩会把低位噪声抹掉）；
- **PNG 无损、BMP 未压缩**，两者都能做 LSB。

常见工具：Stegsolve（看位平面）、`zsteg`（脚本化扫 LSB/通道）、`convert`（ImageMagick 拆通道）、Python + PIL 自行按位提取。

提取方法：逐通道取最低位 → 每 8 位拼一个字节 → 检查是否可打印/是否为 flag。

## 尺寸与结构篡改

PNG 数据块结构：`长度(Length) | 类型码(Chunk Type) | 数据(Chunk Data) | CRC`。
- 长度不可超过 `2^31-1` 字节；
- 修改 PNG 高度（IHDR）可能露出下方隐藏区域；
- 修改后要重新计算 CRC，否则解析器会报错。

JPG 头为 `FF D8 FF`。改高度/宽度的思路同样适用。

## EXIF

拍摄信息、设备、经纬度等都可能藏在 EXIF 里：

```bash
exiftool IMG.jpg
```

## 工具

Stegsolve、QR Reader、`convert`、010 Editor、WinHex、`binwalk`（查附加文件）、`exiftool`、`zsteg`。

## 纪律

1. 先 `file` 确认是 PNG/JPG/BMP/还是"图片里套了别的文件"（后者用 `binwalk`）；
2. LSB 只对无损格式（PNG/BMP）尝试，对 JPEG 不要浪费轮次；
3. 改尺寸前先备份副本，改完验证能否正常解析；
4. 不要只看一个通道就说"检查过所有通道"。

## 停止条件

- 常规通道（RGB / 调色板 / 位平面）、EXIF、附加数据都查完仍无结果 → 汇报已检查的通道与格式，转其他分支。

参考：CTFer 成长之路-Nu1L 战队-Misc 部分。
