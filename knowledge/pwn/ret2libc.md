---
source: "docs/knowledge/Pwn-ret2libc.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# ret2libc（Pwn）

## 思路

动态链接的程序里没有 `system`/`execve` 的直接地址，但 `libc.so` 里有。ret2libc 就是**覆盖返回地址去调 libc 里的函数**，通常目标是 `system("/bin/sh")`。

只剩两个问题：
1. `system()` 在内存中的地址；
2. `"/bin/sh"` 字符串的地址。

## 动态链接与 GOT/PLT

- 动态链接：程序装载时由动态链接器把 `libc.so` 等共享对象装进进程空间，运行时才链接。共享对象在 Linux 上即 `.so`。
- PLT：外部函数的跳转桩；GOT（Global Offset Table）：外部函数/变量的实际地址表。
- 模块内部调用用相对偏移（`call` 的立即数是相对下一条指令的偏移），因此代码可被加载到任意地址；模块间/外部调用通过 GOT 间接寻址。
- GOT 项在**首次调用后**被重定位为真实地址；未调用前指向 PLT 二次跳转。

## 步骤

1. **找溢出点**：`cyclic` 生成模式串，定位返回地址偏移。
2. **泄露 libc 基址**：让程序调用 `puts@plt` 打印某个 GOT 项（如 `puts@got`），返回地址填 `main` 以便再次交互。常见做法是泄露 `__libc_start_main@got` 或直接泄露 `puts@got`。
   ```python
   from pwn import *
   p = process('./demo')
   p.recvuntil(b'Name: ')
   p.sendline(b'A' * offset + p32(puts_plt) + p32(main) + p32(puts_got))
   leaked = u32(p.recv(4))
   ```
3. **算基址**：`libc_base = leaked - libc.symbols['puts']`（或 `__libc_start_main` 对应偏移）。远程必须使用题目提供的 libc 版本，版本不一致不要硬套偏移。
4. **算目标地址**：
   - `system_addr = libc_base + libc.symbols['system']`
   - `binsh_addr = next(libc.search(b'/bin/sh\x00'))`
5. **构造调用链**（注意 `system` 的返回地址槽位）：
   ```python
   payload = b'a' * offset + p64(system_addr) + p64(binsh_addr)
   ```
   64 位调用 `system` 前需保证 `rsp` 16 字节对齐（必要时插入一个 `ret` gadget）。

## 一体化 gadget（one_gadget）

`one_gadget` 是 libc 内可直接得到 shell 的 gadget，用 `libc.one_gadgets` 列出候选；每个候选有寄存器/栈约束，必须验证满足约束才能用。

## 纪律

1. 泄露阶段和调用阶段通常要**两次交互**，第一次的 payload 末尾要放回 `main`（否则拿不到第二次机会）；
2. 泄露出的地址要检查是否像 libc 地址（高位 `0x7f`），不是就说明泄露失败；
3. 用题目给的 libc 算偏移；没有 libc 就先想办法拿到版本（题目描述、调试器符号）；
4. 本地通了再打远程，远程失败优先怀疑 libc 版本与栈对齐。

## 停止条件

- 泄露不出 libc 地址（无 `puts@plt`/可打印函数） → 换路线（ret2text / ret2syscall / partial overwrite），不要反复重发同一 payload。

参考：pwn 知识——ret2libc。
