---
source: "docs/knowledge/Pwn-ret2syscall.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# ret2syscall（Pwn）

## 原理

直接发起系统调用 `execve("/bin/sh", NULL, NULL)`，不依赖 libc。

32 位用 `int 0x80`，寄存器约定：
- `eax` = 系统调用号，`execve` 是 **11（0xb）**；
- `ebx` = `"/bin/sh"` 字符串地址；
- `ecx` = 0；
- `edx` = 0。

64 位用 `syscall`，`rax` = 59，`rdi` = `"/bin/sh"` 指针，`rsi`/`rdx` = 0。

## 控制寄存器

用 `pop` + `ret` 组合的 gadget 链把值依次弹进寄存器：

```
pop eax; ret      -> 0xb
pop ebx; ret      -> &"/bin/sh"
pop ecx; ret      -> 0
pop edx; ret      -> 0
int 0x80
```

栈上按"被 pop 的顺序"排列这些 gadget 地址和对应值。

## 前提与寻找

1. 存在栈溢出且能控制返回地址；
2. 能找到上述 gadget（`ROPgadget --binary demo --only "pop|ret"` 或 `ropper`）；
3. 程序里能找到或能写入 `"/bin/sh"` 字符串（有时需要先 `read` 写入 BSS 再引用）；
4. 栈可执行不是必须（`int 0x80` 在栈上执行 gadget 即可）。

## 纪律

- gadget 顺序与 pop 顺序必须一一对应，写完先在纸上核对一遍；
- `eax` 的系统调用号别写成 10（那是 `mprotect`）；
- 64 位注意 `rdi/rsi/rdx` 与 `rax` 的 pop gadget 是否存在；
- 远程环境下 ASLR 影响 gadget 地址，需先泄露基址（ret2libc 的方式）。

## 停止条件

- 找不到完整 gadget 组合 → 记录已尝试的寄存器与 gadget 类型，转 ret2libc 或 partial overwrite。

参考：ctf-wiki ret2syscall（bamboofox-ret2syscall）实战案例。
