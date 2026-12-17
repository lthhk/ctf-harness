# web-deser playbook

## Problem
识别 Cookie/参数中的序列化对象，确认技术栈后做最小只读验证。

## 何时使用（触发）

- Cookie、隐藏字段、JWT 之外的 token、缓存键或 API 参数里有 Base64/二进制/奇怪对象。
- 解码后出现 `O:8:`、`a:2:`、`s:...`（PHP）、`\x80\x04`/`gAS`（pickle）、`rO0AB`/`AC ED`（Java）、`AAEAAAD`（.NET）、`!!python/object`（YAML）。
- 页面报错包含 `unserialize()`、`pickle.loads`、`ObjectInputStream`、`yaml.load` 等字样。
- 题目出现“反序列化、对象注入、phar、pickle”等描述。

不用于：普通 Base64 编码且无对象结构；登录认证问题（先 `web-auth`）。

## 先识别格式

| 特征 | 技术栈 | 下一步 |
| --- | --- | --- |
| `O:...:"类名":...` / `a:...:{` | PHP serialize | 检查可控字段和魔术方法 |
| Base64 解码后以 `\x80` 开头或 `gAS` | Python pickle | 检查是否直接 `pickle.loads` 用户输入 |
| `rO0AB` / `AC ED 00 05` | Java 序列化 | 确认依赖库和可用 gadget，不要盲试 |
| `AAEAAAD` / `__type` | .NET | 确认反序列化器类型 |
| `!!python/object` / `!!ruby/object` | YAML 反序列化 | 确认是否使用不安全 loader |
| `phar://` | PHP Phar | 检查文件上传/文件操作入口 |

## IF / THEN 规则

| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| Base64 解码出现对象结构 | 可能是序列化入口 | 记录格式/类名，先做只读回显验证 |
| 修改对象字段后页面行为变化 | 字段可控 | 只改非破坏性字段，观察差异 |
| 报错暴露 `unserialize`/`loads` | 确认危险 API | 确认输入是否真的到达该 API |
| 只是普通编码文本 | 不是反序列化 | 停止本技能，回 `web-recon` |
| 需要未知 gadget 链 | 利用条件不足 | 停止，汇报技术栈和缺失依赖 |
| 连续两次相同错误 | 无新证据 | 换字段/换入口或停止 |
| 上传字段是 pickle 文件，页面出现 `decoy` / `current flag` / `real flag` | 入口是 pickle 上传，页面上的 flag 可能是诱饵 | 见下面「上传类靶场的做法」 |

## 上传类靶场的做法（已验证）

页面上出现 `pickle_file` 这类**文件字段**时，`web.request` 发不了它，只有 `web.upload` 能发。
三步，缺一不可：

1. **先建载荷文件**：`sandbox.exec` 的 `argv` 是数组、不走 shell，`python3 -c` 里写 `class`
   会因为 `;` 之后不能跟 `class` 体而语法错误。改用 `stdin_text` 喂多行脚本：
   ```
   sandbox.exec argv=["python3","-"] stdin_text=<多行 python 脚本>
   ```
   脚本把 pickle 字节写进工作区文件（例如 `payload.pkl`）。
2. **再上传**：`web.upload` 用 `workspace_path=payload.pkl`（工作区里的文件），
   `field` 用侦察给出的字段名，`filename` 随意。
3. **最后复核**：重新 `web.request` 那个页面，看服务端渲染出的值有没有变。

服务端是否真的执行了 pickle，看响应就能判断：**载荷在反序列化时抛异常 → HTTP 500**；
不抛但值被丢弃 → 200 且页面不变。所以 500 反而说明「代码执行到了」，
这和「载荷没生效」不是一回事。

### 怎么确认页面上那个值是不是真的 flag 文件的内容

页面的散文不能证明这一点，**服务端实际渲染的是哪个文件才能证明**。
判据是页面自己给出的那段代码：它优先读诱饵文件，没有诱饵文件时才读真 flag 文件。
所以确认方法是：**上传一个删掉诱饵文件的载荷，再重新 GET 一次**。

- 删掉诱饵文件后页面**值不变** → 之前显示的就是真 flag 文件的内容 → 这个值就是答案。
- 删掉诱饵文件后页面**值变了** → 之前显示的是诱饵 → 新的值才是答案，提交新的值。

删诱饵文件的载荷（把文件名换成侦察里看到的那个）：

```python
import pickle, os
class Exploit:
    def __reduce__(self):
        return (os.remove, ('decoy.txt',))
open('payload.pkl', 'wb').write(pickle.dumps(Exploit()))
```

**关键点：页面散文只是线索。** 页面写着「read the real flag file」时，
它可能正在渲染的就是真 flag 文件（此时页面值与 flag 文件一致），
也可能诱饵文件存在、页面渲染的是诱饵。判据是目标自身的文件布局，不是散文。

### 交付

确认之后**提交一次**就交付：先 `candidate.submit`，再
`finish(status=candidate_found, candidate_flag=...)`。
不要重复提交同一个值（重复提交会被进展策略判为无进展并停机）；
没有独立验收器时，交付只能是「未验证交付」，如实记录即可。

## Procedure
- 识别 Cookie/参数中的序列化对象并解码；保留原始值用于对照。
- 从格式特征确认语言/框架，不要凭“像 base64”下结论。
- 用安全探针或错误差异验证可控性；一次只改一个字段。
- 只做只读验证；不要执行破坏性 payload、写 webshell 或持久化。
- 记录请求、解码结果、错误差异和版本线索。

## 停止 / 切换
- 确认是序列化入口且有可控字段 → 按技术栈查对应只读利用路径。
- 无解码特征、无错误差异 → 换 `web-recon`/`web-auth`。
- gadget 依赖未知或需要破坏性操作 → 停止并汇报，不盲目试链。

## Common traps
- 不要把 base64 字符串都当反序列化。
- 不要利用未授权目标。
- 不要在未确认技术栈时套用其他语言的 gadget。

## 每轮只做一个动作
每一轮只输出一个工具调用，不要写说明文字或总结；结论写进工具参数或证据里。

## Evidence rules
- Every conclusion must reference an HTTP response, Artifact, or deterministic recon fact.
- Do not treat model text as verified evidence.
- Stop and replan after two identical failed actions.
