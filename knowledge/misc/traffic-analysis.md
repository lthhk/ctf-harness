---
source: "docs/knowledge/19.Misc-流量包分析.pdf"
version: "1.0"
license: "project-internal"
extracted: "2026-11-30"
---

# 流量包分析（Misc）

PCAP 取证的难点不是解密，而是**在大量无关流量里定位异常并把数据取出来**。整体三步：流量包修复 → 协议分析 → 数据提取。

## 修复

结构异常（缺头、截断、字节序写反）时用现成工具修复：`pcapfix`、`PcapFix Online`。

PCAP 结构（每块 = 4 字节 Block Type + 4 字节 Block Total Length + Body + 4 字节 Total Length）：

| 块类型 | 作用 |
| --- | --- |
| Section Header Block | 文件头，magic `0x1A2B3C4D` 表示字节序，必须存在 |
| Interface Description Block | 描述网卡、LinkType、SnapLen，必须存在 |
| Packet Block | 一个完整数据包 |
| Simple Packet Block | 最小信息的包 |
| Name Resolution Block | IP 到域名的映射 |
| Capture Statistics Block | 丢包等统计 |

## 协议分析

先做**总体把握**（协议分级、端点统计），再做**过滤筛选**（过滤语法、Host、Protocol、contains、特征值），然后找**异常**（特殊字符串、协议某字段、flag 位于服务端响应），最后**数据提取**。

常见关注协议：HTTP(S)、FTP、DNS、WIFI、USB。

## 提取

- Wireshark：`File → Export Objects → HTTP` 导出内嵌对象；
- 命令行：
  ```bash
  capinfos CAP.pcap                 # 包数/时间/协议概况
  tshark -q -z io,phs CAP.pcap      # 协议分层统计
  tshark -q -z conv,tcp CAP.pcap    # 会话统计
  tshark -Y http -T fields -e http.request.method -e http.host -e http.request.uri CAP.pcap
  tshark --export-objects http,outdir CAP.pcap
  tshark -q -z follow,tcp,ascii,0 CAP.pcap   # 跟踪某个 TCP 流
  ```
- DNS/ICMP 隧道：看异常长域名、TXT 记录、ICMP payload 字段，按序拼接；
- USB：先识别设备/端点，再按 HID 报告长度解码键码（键盘与鼠标报告长度不同）；
- TLS：没有 key log/私钥就不要声称能解密。

## 纪律

1. 先统计再过滤，不要一上来就抓包；
2. 每个过滤条件都要有理由（协议、端点、特征值）；
3. 导出的每个对象都单独 `file` 判定类型；
4. 拼接类数据（TXT、ICMP）记录顺序与缺失段。

## 停止条件

- pcap 截断或缺少关键流 → 说明限制（能修复就修复，不能修复就如实说明），不要凭空还原数据；
- 协议层没有任何异常特征 → 汇报已统计的协议与端点，转其他分支。

参考：CTFer 成长之路-Nu1L 战队-Misc 部分、协议分析概述（CTF Wiki）。
