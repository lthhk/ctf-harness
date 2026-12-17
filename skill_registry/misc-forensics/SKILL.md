# misc-forensics

## 何时使用

附件是未知文件、压缩包、图片、音频、pcap，或题目出现“隐写、取证、流量、文件修复、合并、分离”等描述时读本技能。

不用于：带明确 Web 输入点的题（转 Web 技能）；需要逆向/溢出的二进制（转 `rev-analysis`/`pwn-analysis`）。

## 第 0 步：通用分诊

```bash
file ATTACH
xxd -l 64 ATTACH
xxd ATTACH | tail
strings -n 6 ATTACH | head -50
binwalk ATTACH
```

记录：真实类型、文件头/尾、是否有尾随数据、是否多段拼接、熵是否异常。不要只信扩展名。

再按真实类型选一个分支；一次只做一个最小实验。

## A. 压缩包/归档

- 先 `file`、`7z l`、`unzip -l`、`zipinfo -v` 看条目、加密标志、注释。
- ZIP 的“伪加密”：本应未加密但通用位标记为加密；先复制副本，再改副本的加密标志位，不要改原附件。
- 真加密：有已知明文/CRC 线索时考虑已知明文攻击；没有线索时不要对大型密码空间暴力破解。
- RAR/7z：先确认是否加密、是否有注释/恢复记录；工具不支持时记录限制并停止。
- tar/gzip：`tar -tvf`、`gzip -l`；注意多层嵌套（解出后重新 `file`）。
- 合并/分离：用 `binwalk`、`foremost`、`dd` 按偏移提取；提取结果重新分诊。

规则：每层提取后都重新 `file` + `binwalk`，不要假设只有一层。

## B. 文件识别、合并和分离

- 用文件头/尾定位边界：PNG `89 50 4E 47`、JPEG `FF D8`/`FF D9`、ZIP `PK\x03\x04`、GZIP `1F 8B`、PDF `%PDF`。
- 多文件拼接：按头/尾和 `binwalk` 偏移拆分；用 `dd if=... bs=1 skip=... count=...`，并记录偏移。
- 文件尾附加数据：图片/文档末尾可能藏 ZIP/文本；用 `binwalk -e` 或按尾标记提取。
- 修复损坏头：只在副本上补头/改尺寸；改完用 `file` 和解析器验证。
- 分离后用哈希/大小确认提取完整性。

## C. 图片隐写

按格式检查：

- PNG/BMP：`pngcheck -v` 看块和 CRC；检查宽高是否异常、是否有 `tEXt`/`zTXt`/`iTXt`；用 `zsteg` 查 LSB/位平面；必要时用 Python/PIL 读像素做 LSB/通道分析。
- JPEG：`exiftool` 看 EXIF/注释；`steghide info`/`stegseek`（有字典时）检查嵌入；检查 DCT/量化表异常。
- GIF：分帧、调色板、帧延迟；逐帧看 LSB/附加数据。
- 通用：`strings`、`binwalk` 查附加文件；检查图片尺寸/CRC 是否被改（改高度可能露出隐藏区域）。
- 没有 zsteg/stegsolve 时，用 Python 读像素逐位/逐通道输出，不要声称“看过所有通道”。

## D. 音频隐写

- `file`、`exiftool`、`soxi`/`ffprobe` 看格式、时长、采样率、元数据。
- 频谱：用 `sox input.wav -n spectrogram -o spec.png` 或 `ffmpeg` 生成频谱图，再查看是否有文字/图案。
- 波形：检查首尾静音、双声道差异、LSB；用 Python 读取采样做差分/异或。
- 常见：摩斯、DTMF、倒放、慢放、频谱文字、MP3 附加数据。
- 工具不可用时用 Python `wave`/`soundfile` 读取，不要跳过声道和位深检查。

## E. 流量包

1. `capinfos` 看包数、时间、协议；`tshark -q -z io,phs` 看协议分层。
2. `tshark -q -z conv,tcp`/`conv,udp` 找异常会话；按协议过滤：HTTP、DNS、ICMP、USB、TLS。
3. HTTP：`tshark -Y http -T fields -e http.request.method -e http.host -e http.request.uri`；用 `--export-objects http,DIR` 导出对象。
4. 跟踪流：`tshark -q -z follow,tcp,ascii,STREAM`；检查 POST body、上传文件、WebSocket。
5. DNS/ICMP 隧道：看异常长域名、TXT 记录、ICMP payload；按字段提取拼接。
6. USB：先识别设备/端点，再按 HID 报告解码键码；注意鼠标/键盘报告长度不同。
7. 文件提取：导出对象后逐个 `file`/`binwalk`，不要只看第一个流。
8. TLS：没有密钥时不要声称能解密；先找题目是否给 key log/私钥。

## 停止 / 切换

- 未知类型且 `file`+`binwalk`+`strings` 都没有线索 → 停止，汇报文件头/熵/大小。
- 加密归档无已知明文、无字典线索 → 停止，不要暴力。
- 图片/音频常规通道都检查过仍无结果 → 汇报已检查的通道，转其他分支。
- pcap 被截断/缺少关键流 → 说明限制，不要凭空还原。

## 输出契约

每一轮只输出一个工具调用，不要写说明文字或总结：

- 需要规则时：`skill.read(id)`
- 需要资料时：`knowledge.lookup(query)`
- 需要动作时：直接调用对应工具（例如 `web.request`、`sandbox.exec`）
- 得到候选答案时：`candidate.submit(candidate)`
- 确实无法继续时：`finish`，并在参数里写明原因

上面的“当前类别 / 已选技能 / 关键证据 / 下一步 / 停止理由”只用于你决定调用哪个工具，不要写进回复里。

## 配套知识（按需 knowledge.lookup）

- `knowledge/misc/archive-crypto.md`：ZIP/RAR 头尾、通用位标记判定加密/假加密、伪加密修复偏移。
- `knowledge/misc/file-merge-split.md`：常见文件头尾表、cat/copy 合并、binwalk/foremost/dd 分离用法。
- `knowledge/misc/image-stego.md`：LSB 原理与适用格式（JPEG 不可用）、PNG 块结构、EXIF。
- `knowledge/misc/audio-stego.md`：MP3Stego、波形/频谱/LSB 三条线的具体命令。
- `knowledge/misc/traffic-analysis.md`：PCAP 块结构、tshark 统计与导出、HTTP/DNS/USB/TLS 提取。

