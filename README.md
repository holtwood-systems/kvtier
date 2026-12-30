# kvtier

kvtier 是一个围绕 LLM 推理 KV cache 分层存储的研究仓库，主要研究对象是 SGLang HiCache：KV 如何在 GPU HBM、host DRAM 和 storage 之间写入、驱逐、回载，以及这些路径到底能不能带来收益。

仓库包含三部分工作：上游源码阅读、可审计的单卡微基准、以及围绕 SGLang 的 issue/PR 贡献。项目状态为 **active**；目前还没有已合入的上游 PR。

## 基准回答什么问题

单卡基准用四个阶段构造配对实验：

1. `W`：写入前缀，让 KV 备份到 host/storage。
2. `E`：制造足够流量，把前缀从 device 驱逐。
3. `R`：再次请求同一前缀，观察是否从 L2/L3 回载。
4. `P`：用相同长度但独立 cache namespace 的请求做冷 prefill 对照。

核心指标是配对后的 R/P TTFT 中位比。小于 1 表示回载比等长冷 prefill 快；大于 1 表示这条路径在当前配置下反而更慢。结果包会记录 SGLang commit、模型哈希、启动参数、逐请求响应和 Prometheus counter，并由 `validate_results.py` 审计。

## 目前的主要结果

- RTX 4090 / Linux / Qwen2.5-0.5B 上，kernel IO 后端的 L2 回载 8/8 轮命中 host，R/P TTFT 中位比为 0.375，明显快于冷 prefill。见 [`2026-11-05-linux-rtx4090-l2-baseline`](bench/repro-31600/evidence/2026-11-05-linux-rtx4090-l2-baseline/README.md)。
- `hicache-io-backend=direct` 在同一负载下几乎抹掉回载收益，且写入路径显著变慢；这组消融说明了 kernel IO 后端存在的理由。
- `fp8_e4m3` KV 使 device 容量约翻倍，HiCache 链路仍可用，R/P 只轻微变差。
- L3 file 后端既有负结果，也有机制拆分后的正向路径证据：`buffer_only` 和 saltless 对照能观察到 storage 命中，但命中不等于收益——在当前负载下 L3 回载远慢于冷 prefill，而且命中也不等于最终会被请求消费。见 [`2026-11-11-wsl2-rtx5070ti-l3-buffer`](bench/repro-31600/evidence/2026-11-11-wsl2-rtx5070ti-l3-buffer/README.md)。
- WSL2 下的 HiCache 回载崩溃已定位到 `cudaHostRegister` 的 host/device 指针差异；原生 Linux 不需要该 workaround。

这些结果都绑定具体硬件、模型、SGLang commit 和 workload，不能直接外推到多卡、大模型或其他负载。

## 仓库结构

- `bench/repro-31600/`：单卡 HiCache 微基准、客户端、离线测试和结果审计器
- `bench/repro-49221/` 提供分相位负载、逐请求审计和离线测试
- `bench/repro-31600/evidence/`：已归档结果包，包括失败和负结果
- `docs/`：SGLang/vLLM 架构分析、HiCache 数据流和 issue 工作记录
- `patches/`：按上游 commit 绑定的本地补丁
- `contrib/`：上游贡献相关的最小复现、测试和草案
- `PLAN.md`：阶段计划、验收条件和停止条件

目录名 `repro-31600` 是早期保留名；当前单卡基准**不是** SGLang #31600 的完整复现。原 issue 涉及 GLM-5.2、FP8、EAGLE、L2/L3 和多卡 TP/CP，条件不同。

## 常用命令

离线测试：

```bash
make test
```

根据结果包格式选择审计命令，将 `RESULT` 替换为已有文件路径。

```bash
make audit RESULT="bench/repro-31600/results/results-<UTC>.json"
make audit-49221 RESULT="bench/repro-49221/results/results-<UTC>.json"
```

#49221 审计成功时输出单次相位统计。归因前请核对 `limitations` 和
[复测条件](PLAN.md)。需要区分实验失败和记录损坏时，直接运行 Python 审计器。

真实 GPU 实验需要准备匹配的 SGLang 源码、模型和 GPU 环境。客户端依赖、启动方式、L3 对照臂和结果解释见 [`bench/repro-31600/README.md`](bench/repro-31600/README.md)。

## 阅读顺序

1. [`docs/01-sota-survey.md`](docs/01-sota-survey.md)：SGLang/vLLM 分层缓存现状
2. [`docs/02-hicache-dataflow.md`](docs/02-hicache-dataflow.md)：UnifiedRadixCache + HiCache 数据流
3. [`bench/repro-31600/README.md`](bench/repro-31600/README.md)：实验契约和运行方式
4. `bench/repro-31600/evidence/`：按日期查看原始结果包

## 贡献状态

已向上游提交过 [PR #36115](https://github.com/sgl-project/sglang/pull/36115) 和 [PR #36116](https://github.com/sgl-project/sglang/pull/36116)，目前均为未合入关闭；也在相关 issue 下发布过基于本地证据的评论。后续是否继续投入，按 `PLAN.md` 中的停止条件和新的上游状态判断。

## License

[MIT](LICENSE)
