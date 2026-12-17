---
source: "harness 自建（Natas XOR 加密 cookie 关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：XOR 加密的 cookie（已知明文恢复密钥）
检索词：natas xor cookie 加密 密钥 周期 showpassword


## 识别

页面写着 *Cookies are protected with XOR encryption*，源码里有一个
`xor_encrypt($in)`：把每个字节与密钥循环 XOR 后 base64，写进 `Set-Cookie: data=...`。
密钥在 view-source 里被替换成 `<censored>`——**但明文是已知的**。

## 可直接跑的脚本（照抄这个顺序）

这一节就是「XOR 密钥 周期」的完整做法：
密文 base64 解码 → 与已知明文逐字节 XOR 得密钥 → 找出密钥的**周期** → 外推 → 加密新明文 → 放进 Cookie 头。

先用 `sandbox.probe` 确认沙箱里有没有 php（本环境实测没有）；没有就用 python3。
把三处换成实际值（下面是占位示例，**不要照抄这些值**）：
`cookie` = 响应头 `Set-Cookie` 里 `data=` 的值（URL 解码后），
`known` = 源码里 `$defaultdata` 的 JSON（PHP 的 json_encode 不加空格），
`want`  = 你想要的 JSON。

```python
# natas xor 密钥 周期 —— 密文 base64 解码 → 与已知明文逐字节 XOR 得密钥
# → 找出密钥的周期 → 外推 → 加密新明文 → base64 → 放进 Cookie 头
import base64, json, urllib.parse

cookie = "<响应头 Set-Cookie 里 data= 的值，URL 解码后>"
ct = base64.b64decode(urllib.parse.unquote(cookie))

known = json.dumps({"showpassword": "no", "bgcolor": "#ffffff"}, separators=(",", ":")).encode()
key = bytes(a ^ b for a, b in zip(ct, known))

# 密钥往往比已知明文长：恢复出来的 key 是它的**前一段**，
# 所以要找��它的周期，按周期外推到需要的长度，再加密。
period = next((p for p in range(1, len(key) // 2 + 1)
               if all(key[i] == key[i - p] for i in range(p, len(key)))), len(key))
full = bytes(key[i % period] for i in range(max(len(known), 64)))

want = json.dumps({"showpassword": "yes", "bgcolor": "#ffffff"}, separators=(",", ":")).encode()
out = bytes(b ^ full[i] for i, b in enumerate(want))
print(base64.b64encode(out).decode())
```

跑完把输出的那串放进请求头：`Cookie: data=<输出>`。

## 原理与步骤

源码里写明了默认数据：

```php
$defaultdata = array("showpassword"=>"no", "bgcolor"=>"#ffffff");
setcookie("data", base64_encode(xor_encrypt(json_encode($defaultdata))));
```

1. 取 `Set-Cookie` 里的 `data=`（密文，URL 解码后 base64 解码得到密文字节 C）；
2. 源码里的默认 JSON 就是明文 P：`{"showpassword":"no","bgcolor":"#ffffff"}`
   （**PHP 的 json_encode 不加空格**，python 里要用 `separators=(",", ":")`）；
3. 密钥 K = C XOR P（逐字节）；
4. ⚠️ **新明文可能比已知明文长**（`"no"`→`"yes"` 多一个字符）。
   此时第 N+1 个字节要用 `K[N]`，而你只恢复出了前 len(P) 个字节。
   解决办法：**找出密钥的周期**（最小的 p，使得 `K[i] == K[i-p]` 对所有 i≥p 成立），
   再按周期外推 `K[N] = K[N % p]`。
   密钥常常是某个短串重复出来的（周期只有几个字节），所以这个办法很管用；
   若恢复出的 key 看不出周期，才需要换更长明文或爆破。
5. 用外推后的完整密钥把想要的明文加密回去，base64 后作为 `Cookie: data=<值>` 带上再请求；
6. 页面就会打印 `The password for natasN is ...`，那一行里的口令才是答案。

## 实现要点

- 用 `workspace.write` 写脚本、`sandbox.exec` 跑（`["python3","xor.py"]`），别手算；
- XOR 是**逐字节**、密钥按 `key[i % len(key)]` 循环；
- cookie 值要 URL 编码后再放进 `Cookie:` 头；
- 密文要从 **响应头** `Set-Cookie` 里取（不是响应体）。

## 变体

密钥也可能就是**本关的登录口令**（有些关卡如此）。若上面恢复出的密钥解出来不是合法 JSON，
再试一次用本关口令当密钥。
