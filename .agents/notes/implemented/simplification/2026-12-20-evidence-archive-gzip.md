# Agent Note: 大型基准证据改用可逆 gzip 归档，离线判定透明解压

Status: implemented

## Problem

`bench/repro-31600/evidence/` 保存多次 HiCache 实验的原始运行证据。2026-12-20
对抗性审查复核到：全仓 123 个 `.log/.jsonl/.out/.err` 共 12.33 MiB，其中
43 个不小于 64 KiB 的冻结输出占 11.40 MiB；gzip level 9 后约 0.66 MiB。
这些文件不是普通临时日志：server 日志解释服务行为，`samples-*.jsonl` 与
`dmon-*.log` 需要人工审计；其中 `samples-*.jsonl` 还是
[`repro-main-dualarm 离线判定`](../../../../bench/repro-31600/evidence/2026-11-20-main-dualarm/README.md)
和 V1 图的输入。这些证据都不能删除或改写。

同时，证据包已经采用分层留档：大型 `results/*.json` 明确不入库，
入库的是较小的日志、采样、判定输出和 README。直接把所有日志继续以
plain text 入库会让 checkout 体积与实际审计频率不匹配；但把证据外置或
删除又会破坏公开仓库的可复核性。

## Decision

kvtier 的证据归档采用以下最小边界：

1. `bench/repro-31600/evidence/` 中不小于 64 KiB 的既有
   `.log/.jsonl/.out/.err` 冻结输出改为 gzip 归档，文件名追加 `.gz`。
   本批覆盖 43 个文件：31 个 server 日志、10 个大 `samples-*.jsonl`、
   2 个大 `dmon-*.log`。
2. 压缩使用 gzip level 9 且无原始文件名/mtime（效果等价于 `gzip -9 -n`），
   删除原路径前必须用 SHA-256 验证“原文件字节”与“`.gz` 解压字节”完全
   一致。证据冻结对象是解压后的 payload；gzip 只是可逆容器。
3. `bench/repro-31600/evidence/SHA256SUMS` 记录压缩后 `.gz` artifact
   的 SHA-256，可用标准 `sha256sum -c` 核验。该清单只服务压缩 artifact
   完整性，不实施完整 evidence manifest schema。
4. `bench/repro-main-dualarm/plot_v1.py` 与
   `bench/repro-main-dualarm/verdict.py` 对 plain 文件和同名 `.gz` 透明
   读取。离线判定的输入解析、阈值、输出 schema 不变。
5. `results/*.json` 仍按既有策展纪律留档本地不入库；小于 64 KiB 的
   `workload` 日志、metadata、文本说明和结果摘要保持 plain text。未来
   新增证据在归档时按同一阈值判断，不做全仓库无差别压缩。
6. `bench/repro-31600/README.md` 说明归档约定：文档中的逻辑 artifact
   名可以省略 `.gz`，审计对象始终是解压后的 payload。

## Alternatives considered

- **继续全部 plain text 入库** — 直接 `grep`、浏览器阅读和行级 diff 最方便，
  也无需改任何读取工具；但 43 个冻结证据占 11.40 MiB checkout，其中
  server 日志又占 9.13 MiB，体量与日常审计频率明显不匹配，否决。
- **删除大日志或只保留 results/README 摘要** — checkout 最轻，也避免压缩
  格式复杂度；但 samples 是离线判定的原始输入，dmon/server 日志承载机制
  审计细节，summary 无法重建，违背证据不可变性的真实价值，否决。
- **外置 release artifact** — 当前 checkout 更轻，也天然适合二进制；
  但这些证据已经在公开 git 历史里，外置不会缩小历史 pack，还会增加
  发布资产可用性与下载步骤。对最大仍在 MiB 级的日志增加运维面，否决。
- **实施完整证据 manifest** — 机器可读 provenance 与 claim 边界最强；
  但 portfolio 已在 2026-12-20 把完整 evidence manifest schema 降级为
  experimental。当前只需要 artifact 完整性核验，不需要复活无人消费的
  状态机，否决。

## Consequences

- **收益**：43 个大型证据在 checkout 中从 11.40 MiB 降为约 0.66 MiB
  （约 5.8%），离线判定与 V1 绘图仍可直接读取；`SHA256SUMS` 可用标准
  工具核验压缩 artifact；文档继续用稳定的逻辑 artifact 名。
- **代价与已知上限**：
  - 公开 git 历史不会因本批缩小；旧 plain blob 仍留在历史里，压缩副本
    反而新增约 0.66 MiB 历史对象。本决定只改善当前 checkout、浏览噪音
    与未来归档边界，不声称减少 clone pack。
  - `.gz` 不再适合浏览器内直接阅读和行级 diff；审计需用 `zcat/zgrep`
    或仓库离线工具。小文件保持 plain，限制该成本只落在大型归档证据上。
  - `plot_v1.py` 与 `verdict.py` 各自增加小型解压分支；如果未来更多
    工具需要读取证据，不应无限复制分支，应重访共享读取层或外置边界。
- **重访条件**：证据体积继续增长到 checkout 不可接受、需要离线发布资产、
  或压缩 artifact 开始阻碍日常审计时，重访是否改为 release artifact；
  若未来确需机器可读 provenance，按 portfolio 决策只从最小字段起步。

## Verification

- 压缩前逐文件计算原 payload SHA-256；写入 `.gz` 后解压重算，43/43
  完全一致才删除原路径。
- `cd bench/repro-31600/evidence && sha256sum -c SHA256SUMS` 覆盖本批
  43 个 `.gz`；`gzip -t` 同批通过。
- 压缩前固定 `verdict.py` 输出 SHA-256
  `b1d19f61f73dcab7025740b26b7145539f1b7dafb6d46adbb0d90891e462efed`；
  压缩后重跑，输出逐字节一致。
- `plot_v1.py` 的 gzip/plain 读取分支实读 A3 证据：samples 277 行、
  相位事件 4 个、trial 6 条。
- `make test`：44/44 通过；`npm run verify-notes` 通过。
