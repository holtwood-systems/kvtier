# Agent Note: 采集与离线审计共用完成条件

Status: implemented

## Problem

开启 ignore_eos 的请求只收到 1 个 token 和 [DONE] 就能满足 8 个 token
的测量目标。L3 全冷诊断中，采集拒绝零回载，审计却接受负回载。修改
TTFT 摘要或回载增量也能绕过原来的检查。一个仅执行一次 6 token 驱逐
的包即使写了 1200 token 的目标也能通过，阶段快照和最终快照还可互相矛盾。

## Decision

采集时检查 SSE 累计 token 和异常终态，写出 complete 前执行同一份结果包
校验。按原始配对结果复算摘要，按已有计数器快照复算增量。只对所有 R
全冷且有未命中标记的 L3 诊断允许零回载。保留
[L3 路径证据](../feature/2026-11-10-l3-path-evidence-verifier.md)
中的落盘要求。路径判定沿用[分层命中记录](../feature/2026-11-06-workload-l3-tier-validation.md)
的拆分字段。严格 L3 要求 storage 为正，L2 仍按 host 与 storage 之和检查。
L2 直接比较命中比例。旧算法将最低命中数向下取整，在 12 个输入 token、
门槛为 90% 时会把 10 个命中算作合格。门槛更低时甚至会接受完全未命中。

采集前拒绝非有限的等待时间、无效超时和无法产生驱逐压力的无盐共享内容。
读取指标时允许标签中出现空格。按记录中的随机种子核对配对顺序，按
pre_write 到 post_evict 的文件大小变化判断落盘，避免遗漏 W 阶段写入。

根据已记录的容量、驱逐倍数或显式目标，复算驱逐目标和请求数。对所有
阶段快照检查计数值。采集器把结束时的同一份快照写到 post_measure 和
counters_after，两者同时存在时应当一致。可选指标有快照和增量时也核对
差值，旧服务未导出的指标允许为空，旧 L2 包可以没有阶段快照。

## Alternatives considered

- 分别校验可以保持脚本独立，但诊断语义已出现分歧。让采集入口调用审计器，
  其余基准仍可单独导入请求客户端。
- 要求 cached_tokens 等于三级明细之和能发现更多矛盾，但历史 L3 服务
  返回过 cached_tokens 为零且 storage 为正的合法回载。按各层明细判定路径。
- 向下取整能兼容旧阈值计算，却会放宽短请求的最低命中率。直接比较比值
  也避免将浮点乘积向上取整时误拒绝恰好达标的结果。

## Consequences

正式运行 workload.py 时要保留同目录的 validate_results.py。其他基准按
路径导入 SGLangClient 时不加载审计器。生成流中断无法说明缓存是否
被驱逐，缺少直接证据时归类为 unknown。旧包缺失的可选统计字段不补算写回。

## Verification

运行 make test，用合成 SSE 和结果包覆盖截断、回退、诊断和摘要篡改。
`test_validates_stage_counters_and_final_snapshot` 覆盖损坏的阶段值、
可选指标差值和不一致的结束快照。`test_recomputes_eviction_plan` 分别
复算显式 token 目标和按容量比例计算的目标，验证不足整批时的向上取整。
对仓库中本基准的 19 个包运行 validate_results.py，9 个 complete 返回 0，
10 个 failed 返回 1。对照原始指标重算的 84 个计数器快照值与存档一致。
这些检查覆盖客户端和审计器，未启动 SGLang 服务。
