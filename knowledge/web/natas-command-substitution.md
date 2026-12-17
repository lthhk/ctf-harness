---
source: "harness 自建（命令替换的 stdout 被吞进 pattern 时的出路，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：命令替换 的 stdout 被吞进 pattern 时的出路

检索词：natas command substitution 命令替换 stdout pattern 写回 响应 /proc/$$/fd/1 命令注入 严格过滤


## 一句话做法（natas 命令替换 stdout 写回 响应）

（`<目标文件>` 换成实际路径——这一类关卡常是 `/etc/natas_webpass/<下一关账号>`，
但**以源码/页面注释里写的为准**。）

命令是 `grep -i \"$key\" dictionary.txt` 这种形式时，输入落在引号里，
命令替换 `$(cat <目标文件>)` 的 **stdout 会被 shell 收走当成 grep 的搜索词**——
于是页面是空的（**不是没打成功**）。

要把内容真的送到页面上，从替换内部把它**写回外层 shell 的 stdout**
（外层 shell 的 stdout 就是 HTTP 响应）：

```
needle=$(cat <目标文件> > /proc/$$/fd/1)ZZZZ
```

- `/proc/$$/fd/1`：`$$` 在子 shell 里是**父 shell 的 PID**，它的 fd 1 就是响应管道；
- 结尾补一段不会命中的文本（如 `ZZZZ`），这样 pattern 匹配不到任何行，
  页面里只剩你写出去的那几行（否则 grep 会把被搜文件整份打印出来）。

## 症状

命令长这样（输入被引号包住，过滤很严）：

```php
if(preg_match('/[;|&`\'"]/',$key)) { print "Input contains an illegal character!"; }
else { passthru("grep -i \"$key\" dictionary.txt"); }
```

被拦的是 `;` `|` `&` `` ` `` `'` `"`；**空格、`$`、`(`、`)`、`<`、`>`、`\`、`/`、换行都还在**。

于是 `$(cat <目标文件>)` 这种命令替换跑得起来，
但它的 **stdout 被 shell 收走当成了 grep 的 pattern**：页面显示的仍然是 grep 的匹配行，
而口令不在被搜的文件里，所以页面看起来是空的。

**这不是死路**：命令替换**内部**还可以把内容写到**外层 shell 的 stdout**，
而外层 shell 的 stdout 正是 HTTP 响应。

## 把内容写回页面

| 目的 | 写法 |
| --- | --- |
| 把文件内容直接写进响应 | `$(cat <目标文件> > /proc/$$/fd/1)` |
| 顺带执行任意命令并回显 | `$(id > /proc/$$/fd/1)` |

三个要点：

- `$$` 在命令替换 `$( )` 里**不会更新**，仍是外层 shell 的 PID（实测：sh 与 dash 都是
  `outer=$$` 与 `sub=$(echo $$)` 相同），所以 `/proc/$$/fd/1` 就是外层 shell 的 stdout。
- `$PPID` 在 sh 和 dash 里**都是定义的**（实测两者都输出了值），可以拿来用；
  只是它给的是「外层 shell 的父进程」，不是你要的那个 fd 的所有者，别混用。
- 外层 shell 是 `sh -c "grep ..."`，它的 fd 1 是 popen 出来的管道，
  PHP 再把管道里的内容写进 HTTP 响应——所以往这个 fd 1 写，就等于写页面。
- 写完之后 pattern 变成空串，grep 会把被搜文件整份打印出来，页面又长又吵。
  在替换后面补一段不会命中的文本（`ZZZZ` 之类），pattern 就匹配不到任何行，
  页面里只剩下你写出去的那几行：

```
needle=$(cat <目标文件> > /proc/$$/fd/1)ZZZZ
```

## 其它同样能用的字符

| 目的 | 写法 |
| --- | --- |
| 用 IFS 代替空格 | `cat$IFS<目标文件>` |
| 直接从文件读 stdin | `$(cat<<目标文件>)` |
| 把输出写到别处再读回 | `$(cat <目标文件> > /tmp/x)$(cat /tmp/x)` |

## 排查顺序

1. 读源码：命令长什么样？输入有没有被引号包住？过滤器到底拦哪几个字符？
2. `$(cat 文件)` 试一次：如果页面变空，说明它进了 pattern（而不是被打印出来）。
3. 空页面就是信号：改用「从替换内部写回外层 stdout」的办法，
   或者让 pattern 去匹配被搜文件里真正存在的一行。
4. 拿到值之后原样提交，别把中间的路径、命令或自己访问本关用的口令交上去。
