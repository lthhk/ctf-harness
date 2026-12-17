---
source: "harness 自建（Natas 文件上传关卡形态，训练指引阶段一主题）"
version: "1.0"
category: web
---

# Natas：文件上传（上传点被加了限制）
检索词：natas upload getimagesize 文件上传


## 识别

页面有上传表单，原话像：

- *Choose a JPEG to upload (max 1KB)*；
- *For security reasons, we now only accept image files!*（更严的一关）。

## 三种常见的校验，逐个试

| 校验方式 | 表现 | 绕过 |
| --- | --- | --- |
| 只看扩展名 | 非 `.jpg`/`.jpeg` 被拒 | 改成 `.jpg`；或用 `xxx.php.jpg` 双扩展名 |
| 看 MIME（上传的 `Content-Type`） | `image/jpeg` 才收 | 自己指定 MIME（表单里给 `Content-Type: image/jpeg`，但正文是别的） |
| 看文件内容（`getimagesize()` / 魔数） | 说「不是图片」 | 给正文加合法图片头（如 GIF 的 `GIF89a`）后再接你的内容 |

其它常见拦法：大小限制（`max 1KB` 就要把内容压到 1KB 以内）、
黑名单后缀（`.php`/`.phtml`/`.phar`）、`.htaccess` 落地。

## 关键：保存下来的扩展名由表单里的隐藏字段决定

natas upload getimagesize —— 这一节是上传点（getimagesize / 魔数校验那类关卡）的关键：

上传表单里常有一个隐藏字段（`filename`），服务器**不看**你上传的文件名，
而是拿这个字段算扩展名：

```php
$ext = pathinfo($_POST["filename"], PATHINFO_EXTENSION);   // "x.php" -> "php"
$target_path = "upload/" . $random . "." . $ext;
```

所以：

1. 用 `web.upload` 上传一个内容是 PHP 的文件（内容开头放个图片头也行），
   并用 `extra_fields` 覆盖那个隐藏字段：`{"filename": "x.php"}`；
2. 上传成功后页面会回显保存后的路径（形如 `upload/abc123.php`）；
3. 直接 GET 那个路径——服务器会把它当 PHP 执行，响应里就有口令。

`pathinfo` 取的是**最后一段**后缀：`x.php.jpg` 的扩展名仍是 `jpg`，所以字段值要直接以 `.php` 结尾。

## 文件名字段就是路径：落到 webroot 里让它被执行

有的关卡把**请求里的文件名原样当路径用**（或只取其中的目录部分），那就能：

1. 把文件名写成 `../zz.pl`（或 `../x.php`）—— 落到**上一级目录**；
   多写几个 `../` 就落到 webroot；
2. 正文是 CGI/脚本代码。**CGI 脚本要先自己输出头**，
   例如 `Content-Type: text/plain\r\n\r\n` 再输出正文，
   否则响应可能是空的或一片报错；
3. 请求 webroot 里那个文件（`http://目标/zz.pl`）—— 服务端按 CGI 解释执行，
   输出里就有你要的东西（常见是下一关的口令文件）。

落点判断：先请求一下看状态码——200 说明执行了、403 说明目录禁止访问、
404 说明没落在你以为的位置。**临时上传目录常常是 403**，
所以必须靠 `../` 回到 webroot 才能被请求到。

## 上传后如果什么都没发生

- 页面回了 "File is too big" → 内容超过 1KB，压到 1KB 以内；
- 页面回了 "There was an error uploading the file" → 字段名/字段值没对上，
  看 observation 里 `form:` 那行列出的真实字段名；
- 取回上传后的文件时页面原样显示你的内容 → 它没被当 PHP 执行，
  说明扩展名还是 `.jpg`（隐藏字段没改成功）。

## 上传成功后看哪里

上传成功通常会：

- 把文件放到某个可访问的目录（**回显路径**就是入口）；
- 或者**直接把文件内容打印出来**（那里面就有下一关口令）。

## 纪律

- 只上传无害的探针文件，不要覆盖目标上的既有文件，不要写 webshell 去做破坏性操作；
- 上传点在这类关卡里是**取证手段**（读出被拒的内容/路径），不是拿来做后门。

## 上传的 PHP 要真的把口令读出来

natas upload getimagesize —— 上传的内容必须真的读口令，而且保存路径要从响应里读：

上传一个只会 `echo 'Hello'` 的 PHP 没有用——取回它也只会看到那句话。
内容要**去读下一关的口令文件**（N = 下一关的编号，任务目标里写着）：

```php
<?php system('cat /etc/natas_webpass/natasN'); ?>
```

（`readfile('/etc/natas_webpass/natasN')` 等价；内容要小于 1KB。）

## 两个地址别搞混（natas upload）

- **上传发给哪里**：表单的 `action`（观察里 `form:` 那一行写着，这里通常是 `index.php`）；
- **文件保存在哪**：上传成功后响应里回显的 `upload/xxxx.php`。

把 `upload/xxx.php` 当成上传地址会得到 404。

## 保存路径在响应里，不要自己猜（natas upload）

上传成功后响应里会有一句类似

```
The file <a href="upload/abc123defg.php">upload/abc123defg.php</a> has been uploaded
```

**路径就在这句话里**（文件名是服务器随机生成的）——照着它请求那个路径，
不要自己猜目录名或文件名（猜 `upload/test.php` 一定是 404）。
