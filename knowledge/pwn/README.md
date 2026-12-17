---
source: "engineering seed"
version: "1.1"
---

# pwn 知识种子

Pwn 类题目的可复用知识，按需 `knowledge.lookup` 查询：

- `stack-overflow.md`：栈溢出原理、危险函数、偏移计算、canary/PIE/ASLR
- `integer-overflow.md`：整数截断绕过长度检查的链路与 payload 结构
- `ret2libc.md`：GOT/PLT、libc 基址泄露、调用链构造、one_gadget
- `ret2shellcode.md`：可执行区确认、shellcraft 生成、坏字符处理
- `ret2syscall.md`：32/64 位系统调用号与寄存器约定、gadget 链排列

每份笔记的 front-matter 记录来源文档；原始 PDF 在 `docs/knowledge/`，模型只读这里的提炼版。
