# RSA Basic

题目给出一个 RSA 公钥（`public.pem`，格式为 base64 编码的 `n|e`）和一段密文输出
（`output.txt`）。

已知明文是一个正整数 `m`，密文 `c = m^e mod n`。请恢复明文并构造 Flag：

```
flag{<明文整数>}
```

提示：`n` 由两个相近的素数相乘得到；`d = e^-1 mod phi(n)`。
