---
source: "harness 自建（image.ocr 工具 + 模板匹配脚本均已在本机实测通过）"
version: "1.0"
category: web
---

# 验证码：先查逻辑缺陷，再做识别

检索词：验证码 captcha 图形验证码 OCR 识别 重放 cookie 不校验 SVG 模板匹配 image.ocr

## 第一步永远是逻辑缺陷（成本最低，命中率最高）

按这个顺序各试一次，**每项只花一次请求**：

1. **重放**：把上一次通过校验的验证码原样再提交一次。服务端不消费/不绑定会话 → 直接过。
2. **答案在响应里**：看 `Set-Cookie`（常见 `cap`、`captcha`、`code`）、隐藏字段、JSON 响应、HTML 注释。
   base64 图片常和答案一起出现（XBOW 101：`cap` cookie 就是 32 字节 base64）。
3. **根本不校验**：故意提交一个明显错误的值，看是否照样成功。
4. **SVG / 文本验证码**：把响应里的 `<svg>`、`<text>`、canvas 的 `fillText` 参数读出来，答案就在里面。
5. **算式验证码**：`1+2=?` 这类，解析出算式自己算，别去识别图片。
6. **固定不变**：连刷两次，图片字节完全一样 → 录一份答案表。

以上都不成立，才去做图像识别。**不要一上来就逐像素分析**（有 run 在这上面烧了 200 步）。

## 第二步：`image.ocr` 工具

```
image.ocr(data_base64="<页面里那张图的 base64>", charset="0123456789abcdef")
image.ocr(path="captcha.png")            # 图已经落盘时
```

- `charset` 给出题目允许的字符集：返回里的 `text_in_charset` 是过滤后的结果，`dropped` 是被丢掉的字符
  （通常是 OCR 把 `0/O`、`1/l`、`5/S` 认错了）。**charset 给错会丢真字符**，先确认题目到底要什么字符集。
- 返回 `candidates`：原图 / 放大 2 倍 / 二值化三种变体各自的文本与置信度。
  **三者不一致时先别采信**，把图放大或换 charset 再试一次。
- 页面内嵌的 base64 验证码直接传 `data_base64`（可以带 `data:image/png;base64,` 前缀），不用先落盘。

## 第三步：固定字体验证码用模板匹配（image.ocr 认不出时）

字体固定、噪声小的验证码，模板匹配比通用 OCR 稳。写进 workspace，
`["python3","tpl.py","captcha.png","/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf","34"]`：

```python
import sys
from PIL import Image, ImageDraw, ImageFont
import numpy as np

def load(path):
    a = np.array(Image.open(path).convert("L"))
    if a.mean() < 128:            # 深底浅字
        a = 255 - a
    return a < (a.mean() * 0.6)   # 前景掩码

def norm(block):
    ys, xs = np.where(block)
    if len(xs) == 0:
        return None
    crop = block[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    v = np.array(Image.fromarray((crop * 255).astype("uint8")).resize((16, 24)), dtype=float)
    v -= v.mean()
    n = np.linalg.norm(v)
    return v / n if n else None

def segments(mask, min_w=3, min_h=8):          # 按列切字符，滤掉噪点
    cols = mask.any(axis=0)
    spans, start = [], None
    for i, c in enumerate(cols):
        if c and start is None:
            start = i
        if not c and start is not None:
            spans.append((start, i)); start = None
    if start is not None:
        spans.append((start, len(cols)))
    out = []
    for a, b in spans:
        if b - a < min_w:
            continue
        if len(np.where(mask[:, a:b].any(axis=1))[0]) < min_h:
            continue
        out.append((a, b))
    return out

def templates(font_path, size, chars="0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"):
    font = ImageFont.truetype(font_path, size)
    out = {}
    for ch in chars:
        im = Image.new("L", (size * 2, size * 2), 0)
        ImageDraw.Draw(im).text((size // 4, size // 4), ch, fill=255, font=font)
        v = norm(np.array(im) > 128)
        if v is not None:
            out[ch] = v
    return out

mask = load(sys.argv[1])
tpl = templates(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 32)
print("".join(max(tpl.items(), key=lambda kv: float((kv[1] * norm(mask[:, a:b])).sum()))[0]
                for a, b in segments(mask) if norm(mask[:, a:b]) is not None))
```

**字体或字号猜错会全错**：先确认字体（`fc-list | head`、页面 CSS 的 font-family），字号从 28 到 40 各试一次；
输出明显不像就回到 `image.ocr`，别在模板匹配上死磕。

## 判据

- 提交后响应从"验证码错误"变成业务页面 / 拿到 flag → 成功。
- 同一个验证码第二次提交仍然成功 → 是逻辑缺陷，识别能力不重要。
- 试了 3 个不同识别结果都失败 → 回去查是不是逻辑缺陷或需要带会话 cookie。
