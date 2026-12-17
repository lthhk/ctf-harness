---
source: "harness 自建（Perl/CGI 关卡形态：ARGV 文件句柄 + query string 变命令行，竖线变命令管道，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：Perl 关卡——ARGV 文件句柄 + query string 变命令行（末尾 `|` 就是命令）

检索词：natas perl cgi ARGV argv query string 管道 命令执行 open 竖线 上传


## 识别

- 这一关是 **Perl/CGI**（`use CGI;`），页面有一个上传表单（CSV2HTML 之类）；
- 源码里是这样读的：

```perl
if ($cgi->upload('file')) {
    my $file = $cgi->param('file');
    while (<$file>) { ...把每一行按逗号拆开，打印成表格... }
}
```

- 页面还常有一句提示：**「有个二进制/程序需要执行」**（在 webroot 里，setuid 之类）。

## 关键一：字符串 `ARGV` 是特殊的文件句柄

Perl 里文件句柄 `ARGV` 是特殊的：`<ARGV>` 表示「按 @ARGV 里的每个元素依次当文件读」。
所以当 `$cgi->param('file')` 得到的值**正好是字符串 `ARGV`** 时，
`while (<$file>)` 就变成了「从 @ARGV 读」。

怎么让 `param('file')` 返回 `ARGV`：

- 这个字段要**同名出现两次**：一个**文本字段** `file=ARGV`，一个**文件字段** `file=@…`；
  文件字段负责让 `$cgi->upload('file')` 成立（否则脚本走另一支，只打印表单）；
  文本字段负责把 `param('file')` 的值变成 `ARGV`；
- **文本字段必须排在文件字段前面**：CGI.pm 按 multipart 里的顺序返回同名参数，
  第一个才是 `param()` 的值。

## 关键二：@ARGV 来自 query string

CGI 规范里，**query string 会作为脚本的命令行参数**传进来（用 `;` 分隔成多个参数），
于是 @ARGV 就是 query string 的各段。

## 关键三：末尾的 `|` = 命令管道

Perl 打开一个名字时，名字**以 `|` 结尾**就不是文件，而是一条**要执行的命令**
（`cmd|` = 执行 cmd 并读它的 stdout；`"|cmd"` 则是把命令输出写成文件）。

三者拼起来：

```
POST /index.pl?<命令>|
multipart:
  1) 文本字段  file=ARGV          ← 必须在前
  2) 文件字段  file=@任意文件     ← 让 upload('file') 成立
```

服务器就会：读 @ARGV → 拿到 `<命令>|` → 当成命令执行 → 把 stdout 拆成 CSV 表格显示出来。

## 先在沙箱里验一行（不用打目标就能确认机制）

```bash
perl -e '@ARGV=("id|"); my $f="ARGV"; while(<$f>){print}'
```

能打出 `id` 的输出，就说明「字符串 ARGV + 末尾竖线 = 命令」这条路在本机成立；
打不出东西说明你少了 `ARGV` 这个特殊名字（普通的命令串当文件名是打不开的——
Perl 只会把 `|` 形式交给**显式 open**，而 `ARGV` 这个名字是特例）。

## 步骤

1. 先用无害命令确认这条路通了，比如列目录：`?/bin/ls -al .|`（空格要编码成 `%20`，
   `|` 保持原样）。表格里应该出现目录内容。
2. 页面说「有个二进制需要执行」时，从上一步的列表里找到它的名字和权限
   （`-rwsrwx---` 这种 **setuid** 的就是它）。
3. 执行它：`?./那个二进制|`（相对路径就写 `./名字`）。它的输出里就是这一关要交的东西。
4. **交付物是下一关的登录口令**（不是命令回显本身）。

## 容易踩的点

- 文本字段和文件字段**同名**，且**文本在前**；顺序反了就会读到上传的正文（表格里显示你上传的内容）。
- 只发文本字段不行——`upload('file')` 不成立，脚本走另一支，只会打印表单。
- query string 里的空格要编码（`%20`）；竖线不用编码。
- 表格里出现逗号会被拆成多列——口令里没有逗号，不影响。
