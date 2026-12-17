---
source: "docs/knowledge/Pwn-栈溢出原理.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# 栈溢出原理（Pwn）

栈溢出 = 向栈上某变量写入的字节数超过它申请的字节数，破坏相邻变量（含返回地址）。前提两条：**程序向栈写数据**，且**写入长度未被良好控制**。

## 危险函数

- 输入：`gets`（读一行、遇 `\0` 停，忽略长度）、`scanf`、`vscanf`
- 输出：`sprintf`
- 字符串：`strcpy`、`strcat`、`bcopy`

## 确定填充长度

1. 栈布局：局部变量 → saved EBP → 返回地址；
2. 相对 EBP 的偏移可直接从反编译结果读出（IDA 显示 `char s[12] // [bp-14h]` → 到返回地址距离 = 偏移 + 4）；
3. 也可用 `cyclic` 生成模式串：`cyclic -l <addr>` 直接给出偏移；
4. 相对 ESP 的索引要调试后再换算成 EBP 相对。

目标地址不同，填充长度不同：覆盖返回地址看 saved EBP；覆盖栈上变量要精确算；覆盖 BSS 变量要看该变量的实际地址。

## 小端序

x86 小端存储：`0x0804843B` 在内存中是 `\x3b\x84\x04\x08`。终端不能直接输入这些字节，用 pwntools 的 `p32()` 构造。

```python
from pwn import *
payload = b'a' * 0x14 + b'bbbb' + p32(success_addr)
```

其中 `0x14` 是缓冲区到 saved EBP 的距离，`bbbb` 占位覆盖 saved EBP，`success_addr` 覆盖返回地址。

## 编译与保护

```bash
gcc -m32 -fno-stack-protector demo.c -o demo   # 32 位 + 关闭 canary
gcc -no-pie demo.c -o demo                     # 关闭 PIE（gcc 默认带 --enable-default-pie 时需要）
checksec demo                                   # 看 RELRO/canary/NX/PIE
```

`/proc/sys/kernel/randomize_va_space`：0=关 ASLR，1=普通（栈/mmap/so 随机），2=增强（含堆随机）。**只在本地沙箱内调整，不要改宿主机配置。**

## ROP

ROP = Return-Oriented Programming：用以 `ret` 结尾的 gadget 片段改写栈上的返回地址，从而控制执行流，绕过 NX（栈不可执行）等防护。

成立条件：
1. 存在栈溢出且能控制返回地址；
2. 能找到所需 gadget 及其地址（PIE 开启时地址每次不同，需要泄露）。

基本形态：ret2text、ret2shellcode、ret2syscall、ret2libc。

## 纪律

1. 先 `file` + `checksec` 确认架构与保护，再决定路线；
2. 偏移必须用 cyclic 或反编译验证，不要目测；
3. payload 在本地先跑通，再打远程；
4. 拿到 shell 后只读题目要求的证据（如 flag 文件），不落地持久化、不横向移动。

## 停止条件

- 超长输入不崩溃 → 说明不是这条溢出路径，回到输入通道重新定位；
- 连续两条利用路线都失败 → 记录已排除的保护组合与假设，切换分支。

参考：栈溢出漏洞原理详解与利用。
