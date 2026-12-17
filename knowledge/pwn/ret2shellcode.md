---
source: "docs/knowledge/Pwn-ret2shellcode.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# ret2shellcode（Pwn）

## 前提

栈溢出之上还需要**shellcode 所在区域可执行**（NX 关闭，或把 shellcode 放到可写的可执行段）。

## 获取 shellcode

1. 自己写汇编，用 `objdump` dump 出机器码；
2. pwntools 的 `shellcraft`：
   ```python
   from pwn import *
   sc = shellcraft.sh()
   sc = asm(sc)
   ```
3. 公开的 shellcode 库（注意架构与坏字符）。

## 利用步骤

1. `cyclic` 测出溢出点，构造初步 payload；
2. 找可控的写入位置：BSS 段或栈；
3. 用 GDB `vmmap` 看目标段的地址与权限（确认可写、可执行）；
4. 先把 shellcode 送到该区域；
5. 再用溢出覆盖返回地址，跳到 shellcode 地址。

```python
sc = asm(shellcraft.sh())
buf_addr = 0x0804a010
payload = sc.ljust(0x100, b'\x90') + b'B' * offset + p32(buf_addr)
```

## 纪律

- 避开坏字符（`\x00`、`\x0a` 等）；必要时做编码或改用 `jmp rsp` 跳板；
- 确认 shellcode 所在内存**同时可写可执行**（`readelf -l` 看段权限）；
- 入口地址要按题目实际布局计算，不要照抄示例偏移；
- 本地先跑通（`process`），再打远程。

## 停止条件

- NX 开启且找不到可写可执行区域 → 这条路线不成立，转 ret2libc / ret2syscall / partial overwrite。

参考：ret2shellcode 实战案例。
