# Agent Note: 独立审计 #49221 相位与请求结果

Status: implemented

## Problem

`bench/repro-49221/workload.py` 按相位保存请求、计数器和冷探针。
[客户端落盘修复](../bug-fix/2026-12-29-benchmark-output.md)
保证了新采集的基本完整性。`make audit` 只读 #31600 的 W/E/R/P
格式，复核 #49221 的串行、突发和重复访问过去依赖手工阅读汇总。相位丢失、
salt 错位或计数器重置都可能改变结论。

## Decision

`bench/repro-49221/validate_results.py` 只使用 Python 标准库。按下列顺序
读取一个本地 JSON 对象。校验失败只输出字段路径、相位索引和固定原因，避免输出
参数、请求体、异常原文和任何认证值。全程不连接 SGLang、不访问存储后端。

| 层次 | 判据 | 必须拒绝的单点变异 |
|---|---|---|
| 身份 | `schema_version=1`、`benchmark=sglang-hicache-admission-shortfall`、非空 run id、已知状态。新包禁止出现管理认证参数 | 其他 benchmark、running、failed 缺错误说明 |
| 负载 | complete 检查 40 位十六进制上游版本、服务配置、正数长度、请求数、明确的 phase_set | 相位重复、漏相位、颠倒顺序或并发数不符 |
| 请求 | 每相位恰有 `args.requests` 条，rid 全局唯一，非空 salt 在相位内互异，跨相位按请求索引一致。检查输入长度、分层计数非负且总和不超输入，`0 < ttft_s <= total_s` 且有限 | 用并发数当样本数、重复请求、替换单行 salt、NaN、布尔计数 |
| 汇总 | 从请求重算 n、TTFT 中位数与均值、缓存总量与中位数、storage 命中请求数与 token 总和。TTFT 相对容差 `1e-9`、绝对容差 `1e-12` 秒，其余精确相等 | 只改汇总或只改一条请求，修改 wall_s 为非正数 |
| 计数器 | 按 reason 从 `counters_after` 减 `counters_before`，仅允许新出现的序列按零起算，逐项核对 `unfulfilled_deltas`。记录 drain 是否收敛 | 负增量、计数器消失、漏 reason、伪造增量 |
| 结束 | 如开启 profile，start 和 stop 各一次，顺序、相位与参数一致。冷探针使用独立 salt，device、host、storage 和 cached 总计均为零 | 只有 start、错误结束相位、冷命中 |

`judgment` 顺序固定为 seed、serial、burst16-a、burst16-b、burst32、
repeat32-a、repeat32-b，对应并发 1、1、16、16、32、32、32。
`gradient` 为 seed、serial、burst4、burst8、burst16、burst32，
对应并发 1、1、4、8、16、32。测试夹具独立列出期望，避免与生成器共用
一份错误的常量。首个合成样本每相位各 2 条，分别取 storage 0 和 4，
期望命中 1 条且总计 4。把第二条改为 0 但保留原汇总必须失败。

K1 先在单份 complete 包中按 salt 对齐 serial 和突发请求。机器可读输出只给
重算的相位指标、排空状态和限制。已知 reason 按白名单输出，新增标签逐项核对
后只给合计，禁止回显未知键。相位之间也要检查累计计数器是否回退。没有跨包
配对或独立重复时，只给描述性统计，不判定上游问题是否复现。

## Alternatives considered

- 复用 #31600 的命令可以减少工具数量。两种数据分别按试次和相位配对，
  复用入口容易让一种格式意外跳过另一种的检查。保留原入口和返回码。
- 直接使用采集器的汇总函数最容易保持一致。审计器应独立读取原始行并重算，
  才能发现采集端的计算错误。

## Consequences

在仓库根目录用 `make audit-49221 RESULT="$result"`。需要区分失败类型时直接
执行 `python3 bench/repro-49221/validate_results.py -- "$result"`。完整且自洽
返回 0 并在标准输出打印 JSON，结构有效的 failed 包返回 1，缺文件、非法格式
或矛盾返回 2。Make 入口只区分成功和失败。旧包中管理认证参数即使为 null
也拒绝。历史包缺必需快照时证据不足，不能补零或覆盖原件。

无 serial 存储命中、未采集 reason、排空未收敛或未确认写入时，报告在
`limitations` 给出限制。`drain_converged` 记录客户端的轮询结论。
`backup_caught_up` 只比较该次采样的 acked 和 enqueued，缺测返回 null。
两者有记录时还须落在对应计数器的前后快照区间内。新增入口可独立回滚，
无需迁移已有结果包。

并发度是并发上限。仅有相位耗时无法证明所有请求同时运行。静默轮询也可能让
drain 判定收敛，不能单凭这个字段断言所有写入均已收到确认。需要更强结论时
先补采样和独立对照，再另行决定是否占用设备。

## Verification

`make test` 分进程运行两套同名测试模块，#31600 通过 69 项，#49221 通过
14 项。后者以 `python -I -S` 运行 CLI，覆盖两种相位表、逐字段篡改、
非有限数值、聚合溢出、输出脱敏和文件不变性。用模拟服务运行采集器再审计
生成的 JSON，覆盖同一相位启停剖析和零等待时间的排空记录。

2026-12-30 对 8 份 #49221 历史包分别执行两次，原件哈希不变。1 份 failed
返回 1，7 份 complete 返回 2，其中 5 份首先缺少快照，2 份首先命中旧认证
字段检查。另 1 份剖析结果不参与回放。#31600 历史包仍为 9 份返回 0、
10 份返回 1。测试没有启动 SGLang 或获取新的硬件测量。
