---
source: "docs/knowledge/Pwn-整数溢出.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# 整数溢出（Pwn）

## 类型与范围

| 类型 | 字节 | 范围 |
| --- | --- | --- |
| short | 2 | 0~32767（0~0x7fff） |
| unsigned short | 2 | 0~65535（0~0xffff） |
| int | 4 | -2147483648~2147483647 |
| unsigned int | 4 | 0~4294967295 |
| long | 8 | -2^63~2^63-1 |
| unsigned long | 8 | 0~2^64-1 |

赋值超出范围时高位被截断，编译器会给出 `-Woverflow` 警告：

```c
unsigned short int a = 1;
unsigned short int b = 65537;   // warning: large integer implicitly truncated
// b 变成 1，于是 a == b
```

## 利用形态

典型场景：长度字段用了窄整数（`unsigned __int8`、`unsigned short`），检查用截断后的值，拷贝用真实长度。

```c
void __cdecl check_passwd(char *s) {
    char dest;                 // [ebp-14h]
    unsigned __int8 v2;        // [ebp-9h]，1 字节保存长度
    v2 = strlen(s);
    if (v2 <= 3u || v2 > 8u) { puts("Invalid Password"); }   // 只允许 4~8
    else { strcpy(&dest, s); }  // dest 只有 0xb，这里却按 0x200 拷贝 → 栈溢出
}
```

链路：`read(0, &buf, 0x199)` 实际写入 0x199 字节，但 `v2` 只有 8 位 → 长度被截断（例如 262 → 6），通过了 `4 <= v2 <= 8` 的校验，随后 `strcpy` 把整段 payload 拷进 0xb 大小的 `dest`，覆盖返回地址。

payload 结构：填充垃圾 + 覆盖 saved EBP + 覆盖返回地址（后门函数如 `what_is_this(){ system("cat flag"); }`）+ 额外填充以满足长度检查。

## 检查清单

1. 长度/索引变量的**实际类型**是什么（`unsigned __int8` / `short` / `int` / `size_t`）；
2. 检查用的值和真正使用的值是不是同一个变量、同一份数据；
3. 有无乘法溢出（`count * size` 在 32 位下回绕）、有无负数转无符号；
4. `read`/`recv`/`fread` 的长度参数来自外部输入且未经校验。

## 纪律

- 优先用本地构造确认截断行为（例如打印 `sizeof` 与赋值后的实际值），不要凭直觉猜；
- 先确认截断确实能绕过长度检查，再接上返回地址控制；
- 远程 libc/偏移不确定时不要套用本地数值。

## 停止条件

- 找不到窄整型截断点 → 说明这条路不成立，回到输入通道与检查逻辑重新定位。

参考：整数溢出、pwn 学习（整数溢出）。
