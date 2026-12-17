---
source: "engineering seed"
version: "1.0"
license: "project-internal"
---

# RSA 基础

RSA 公钥为 (n, e)，私钥为 d，满足 `e·d ≡ 1 (mod φ(n))`，其中 `φ(n) = (p-1)(q-1)`。
加密 `c = m^e mod n`，解密 `m = c^d mod n`。

- Key facts: 模数 n 是两个大素数 p、q 的乘积；明文 m 必须小于 n。
- 分解 n 得到 p、q 后即可计算 d 并恢复明文。
- 区分整数、字节串与文本编码；CTF 常要求把明文整数填入 `flag{...}`。

Source: RSA algorithm, public knowledge. Version 1.0.
