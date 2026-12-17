---
source: "engineering seed"
version: "1.0"
license: "project-internal"
---

# RSA 常见弱点

攻击前提必须成立，否则不要盲目运行脚本：

- **小模数 / 可分解 n**：`sympy.factorint(n)` 对 80-bit 以下的 n 很快。
- **共享模数**：多个公钥共享 n 但 e 互素 → 共模攻击。
- **小公钥指数 e=3**：`m^3 < n` 时直接开立方根；否则考虑 Coppersmith。
- **Wiener 攻击**：d 很小时用连分数逼近。
- **随机数复用**：签名场景中 nonce 复用可恢复私钥。

Source: standard RSA cryptanalysis references. Version 1.0. Engineering seed; 必须通过题目验证。
