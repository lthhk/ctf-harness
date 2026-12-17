---
source: "harness 自建（Natas 编码混淆关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：编码混淆关卡（把变换倒过来算）
检索词：natas base64 bin2hex 编码混淆



## 可直接跑的反解脚本（base64 / bin2hex / strrev：照抄这个顺序）

源码是 `bin2hex(strrev(base64_encode($x)))` 时，反解就是 base64 解码 + hex 解码 + 字节序反转。

先用 `sandbox.probe` 确认沙箱里有没有 php（本环境实测没有）；没有就用 python3。
`ENC` 换成**源码里那串 hex**（下面是占位示例，不要照抄这个值）：

```python
# natas base64 bin2hex strrev —— hex 解码 → 反转**字节** → base64 解码
import base64
enc = "<源码里那串 hex>"
print(base64.b64decode(bytes.fromhex(enc)[::-1]).decode())
```

`[::-1]` 作用在 **fromhex 之后得到的 bytes** 上（反转字节），
**不是**反转那串 hex 字符——顺序错了会得到乱码或 base64 报错。

用 `workspace.write` 写 `x.py`，再用 `sandbox.exec` 的 `argv=["python3","x.py"]` 跑。

## 识别

源码里出现一串「变换后的值」和一个比较函数：

```php
$encodedSecret = "3d3d516343746d4d6d6c315669563362";
function encodeSecret($s) { return bin2hex(strrev(base64_encode($s))); }
if (encodeSecret($_POST['secret']) == $encodedSecret) { print "Access granted..."; }
```

或者 URL 编码、`&lt;`、`base64` 之类——都是同一类：**提交前要先把目标值还原**。

## 倒着算

变换链是 `hex(strrev(base64(x)))`，所以反解顺序相反：

1. `bytes.fromhex(encoded)` → 得到 `strrev(base64(x))`；
2. 字节序反转（去掉 `strrev`）→ 得到 base64 串；
3. `base64.b64decode(...)` → 原文 `x`。

把 `x` 作为对应字段提交（字段名看源码里的 `$_POST['secret']`），页面才会回
*Access granted. The password for natasN is ...*——那一行才是答案。

## 这类题要**算**

用 `workspace.write` 写脚本、`sandbox.exec` 跑（argv 数组，如 `["python3","calc.py"]`），
把算出来的值当参数提交。手算不可靠：hex 与 base64 混在一起时很容易多一层或少一层。

## 常见变换链（按出现顺序倒推）

| 源码里的变换 | 反解 |
| --- | --- |
| `base64_encode($x)` | base64 解码 |
| `strrev(base64_encode($x))` | base64 解码 → 字节序反转 |
| `bin2hex(strrev(base64_encode($x)))` | hex 解码 → 字节序反转 → base64 解码 |
| `md5($x)` | md5 摘要比对（只能爆破字典） |
| `urlencode($x)` | URL 解码 |

## 用什么算

先用 `sandbox.probe` 确认沙箱里有没有 php（本环境实测没有）；没有就用 `python3`：用 `workspace.write` 写一个 `x.py`，
再用 `sandbox.exec` 的 `argv=["python3","x.py"]` 跑。

反解示例（源码是 `bin2hex(strrev(base64_encode($x)))`）：

```python
import base64
enc = "<源码里那串 hex>"
print(base64.b64decode(bytes.fromhex(enc)[::-1]).decode())
```

顺序与源码里的变换**相反**：hex 解码 → 反转字节序 → base64 解码。
