# pwn-analysis

## 何时使用

题目给出 ELF/PE 二进制、源码或远程服务，出现溢出、崩溃、ROP、shellcode、ret2*、整数溢出、格式化字符串等描述时读本技能。

不用于：没有二进制/服务的纯算法题；未授权目标。只在授权靶场或本地沙箱内测试。

## 第 0 步：保护与崩溃分诊

1. `file` 确认架构/位数/动态链接；`checksec` 或 `readelf -lW` 看 NX、PIE、canary、RELRO。
2. 运行一次基准输入，确认正常行为；再用超长输入观察崩溃。
3. 有 core/调试器时确认崩溃地址和寄存器；没有则用 `dmesg`/退出码推断。
4. 记录：输入通道、长度限制、是否过滤字节、是否 fork/多次交互。

先回答：返回地址是否可控？有没有可直接调用的 win 函数？NX/PIE/canary 是否开启？

## 分支决策

| 观察 | 分支 |
| --- | --- |
| 有 `win`/`flag`/`system` 调用函数，参数可控 | A. ret2win |
| NX 开启，无 win，有 libc | B. ret2libc |
| NX 关闭，栈/堆可执行 | C. ret2shellcode |
| 有 syscall/int 0x80 gadget，无 libc | D. ret2syscall |
| canary 开启 | E. 先泄露 canary |
| PIE 开启 | F. 先泄露基址 |
| 长度检查可被整数截断/符号绕过 | G. 整数溢出 |
| 格式化字符串可控 | H. 格式化字符串 |
| 堆分配/释放/UAF | I. 堆分诊 |

## A. ret2win

- 确认偏移后，把返回地址改为 win 函数地址。
- 32 位：参数按栈传；64 位：参数用 `pop rdi; ret` 等 gadget，注意 `system` 前 16 字节栈对齐。
- 若 win 内有 `system("/bin/sh")`，直接跳转；否则检查是否需要先设置参数。

## B. ret2libc

1. 先泄露 libc：用 `puts`/`write`/`printf` 输出 GOT 项（如 `puts@got`），再返回 `main` 或已知地址。
2. 用泄露值减去本地/题目提供的 libc 符号偏移，得到 libc 基址；远程 libc 未知时先确认题目是否给 libc 文件。
3. 第二次发送：`pop rdi; ret` + `/bin/sh` 地址 + `system` 地址；64 位注意栈对齐（可加一个 `ret` gadget）。
4. 32 位：`system` 返回地址 + 填充 + `binsh` 参数。

规则：libc 版本不匹配时不要硬套偏移；优先找题目附带的 libc 或泄露多个符号。

## C. ret2shellcode

- 确认 NX 关闭且有可写可执行区域（栈/BSS/`mmap`）。
- 把 shellcode 放在可控缓冲区，跳转到其地址；若地址随机化，先泄露栈地址或用 `jmp rsp` gadget。
- 避免坏字符（`\x00`、`\n`）；先本地验证 shellcode 长度和入口。

## D. ret2syscall

- 32 位：用 `pop eax; pop ebx; pop ecx; pop edx; int 0x80` 设置 `execve("/bin/sh",0,0)`。
- 64 位：用 `pop rax; pop rdi; pop rsi; pop rdx; syscall`，rax=59。
- 没有 `/bin/sh` 字符串时，先写入可写内存再引用；注意 gadget 地址和 PIE。

## E. canary

- 先找泄露点：格式化字符串、越界读、`puts` 输出未初始化栈、逐字节爆破（仅本地/允许场景）。
- 拿到 canary 后，在溢出 payload 中保留原值，再覆盖返回地址。
- 不要盲猜 canary；失败会直接终止进程。

## F. PIE

- 先泄露代码地址（GOT/返回地址/格式化字符串），计算基址。
- 只有低 12 位固定时，可考虑部分覆盖返回地址的低 2 字节；先确认目标偏移。
- 每次交互后重新计算，不要复用上一次的绝对地址。

## G. 整数溢出

- 找长度/索引的类型：`int`/`short`/`size_t` 转换、乘法溢出、负数转无符号。
- 构造能通过检查但实际长度超界的输入；先本地确认崩溃点。
- 通过后再接 A/B/C/D 的返回地址控制。

## H. 格式化字符串

- 先定位参数偏移：`%p` 序列或 `AAAA%x...`。
- 泄露：用 `%s` 读 GOT 中的 libc 地址；写入：用 `%n`/`%hn` 分段写。
- 只做通过校验/获取 flag 所需的最小写入，不做破坏性修改。

## I. 堆分诊

- 确认分配器（glibc 版本）、分配/释放顺序、是否有 UAF/双重释放/越界写。
- 本地用调试器观察 chunk 元数据；复杂利用（tcache/fastbin/house of）先确认保护与版本，再查对应资料。
- 若题目只涉及简单溢出，不要过度复杂化。

## 停止 / 切换

- 超长输入不崩溃、偏移找不到、或连续两个模式无控制 → 停止，检查输入通道/长度限制/是否走了不同分支。
- 本地成功但远程失败 → 优先怀疑 libc/ASLR/栈对齐/坏字符，不要反复重发同一 payload。
- 取得 shell 后只读取任务要求的证据（如 flag 文件），不落地持久化、不横向移动。

## 输出契约

每一轮只输出一个工具调用，不要写说明文字或总结：

- 需要规则时：`skill.read(id)`
- 需要资料时：`knowledge.lookup(query)`
- 需要动作时：直接调用对应工具（例如 `web.request`、`sandbox.exec`）
- 得到候选答案时：`candidate.submit(candidate)`
- 确实无法继续时：`finish`，并在参数里写明原因

上面的“当前类别 / 已选技能 / 关键证据 / 下一步 / 停止理由”只用于你决定调用哪个工具，不要写进回复里。

## 配套知识（按需 knowledge.lookup）

- `knowledge/pwn/stack-overflow.md`：危险函数清单、偏移计算、p32/p64 构造、canary/PIE/ASLR 开关。
- `knowledge/pwn/integer-overflow.md`：整数截断绕过长度检查的完整链路与 payload 结构。
- `knowledge/pwn/ret2libc.md`：GOT/PLT 与 libc 基址泄露、两次交互的调用链、one_gadget。
- `knowledge/pwn/ret2shellcode.md`：可执行区确认、shellcraft 生成、坏字符处理。
- `knowledge/pwn/ret2syscall.md`：32/64 位系统调用号与寄存器约定、gadget 链排列。

