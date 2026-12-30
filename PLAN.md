# kvtier 后续开发计划

2026-12-30 更新

## 目标与边界

主线保持为：SGLang HiCache / vLLM KV offloading 学习，聚焦 CPU 侧 KV 分层存储，
用可复现实验支撑上游贡献和面试材料。开发顺序固定为：

```text
可复现环境 → 正确性与路径证据 → 性能结果审计 → 数据驱动优化 → 上游贡献
```

单卡 L2 基准只能说明指定模型、指定设备和指定配置下的 host 回载表现；它不能代表
多卡、L3、EAGLE 或问题 #31600 的完整复现。没有真实 GPU 结果包和审计记录时，不发布
性能结论。

## 接手顺序（2026-12-30）

K0 和 K1 的单包统计已在 CPU 上完成。接手时先核对证据，#31600 用 W/E/R/P
试次，#49221 用固定相位的逐请求记录。下方 11 月记录保留当时的实验口径。

| 顺序 | 实施位置与交付 | 通过与停止条件 |
|---|---|---|
| [x] K0 回归 | `make test` 分进程运行两组离线测试，含客户端清理、相位错序、计数器回退和冷探针反例 | #31600 通过 69 项，#49221 通过 14 项。保留 `make audit RESULT=...` 的原格式与行为 |
| [x] K0 审计 | `make audit-49221 RESULT="$result"` 运行[独立相位审计](.agents/notes/implemented/testing/2026-12-30-admission-result-audit.md) | 直接调用 `python3 bench/repro-49221/validate_results.py -- "$result"` 可区分完整 0、实验失败 1、证据缺失或矛盾 2。Make 仅区分成功和失败 |
| [x] K1 单包统计 | 同一运行按 salt 和请求索引配对 serial 与各 burst。成功时输出 JSON，含各相位 storage 命中请求率、storage token 总数、TTFT 中位数、各已知 reason 增量和额外原因总量 | `limitations` 非空时先查限制。`drain_converged` 和 `backup_caught_up` 分开看。完整记录也可能零命中 |
| [ ] K1 独立重复与归因 | 取得两次独立运行的严格审计结果，按[原设计第 5 节](docs/bench-design/2026-11-20-repro-49221.md)依次复核 G0 和 G1/G2。先核对模型、版本、存储配置和请求形状 | 原 32 请求设计要求 seed 写入至少 32 × 5888 token，serial 至少 31 条 storage 命中。缩小样本只验证工具。分母为零不报比值。未排空、缺快照、计数器回退或 cold 命中时停止归因 |
| [ ] K2 受控复测 | 仅在有可判别假设、设备与运行授权后做单变量对照。保存两臂实际配置、版本、原始请求和审计结果 | 假设未获支持也记录负结果。重跑、修改上游、发布评论或 PR 分别决策 |

本轮只读回放 #31600 的 19 份历史 JSON，9 份 `complete` 返回 0，10 份
`failed` 返回 1。另对 #49221 的 8 份历史 JSON 各运行两次，文件哈希不变。
1 份 `failed` 返回 1，7 份 `complete` 均缺少成对计数器快照，返回 2。
其中 2 份首先触发旧认证字段检查。另 1 份剖析包未纳入回放。保留历史原件，
不补零。这批材料不足以按新契约判定复现或发布性能结论。

## 当前已完成

- [x] 初始化根级 Git 边界；未暂存、未提交、未推送。
- [x] 增加 `.gitignore`，忽略本地环境、模型材料、实验结果、Python 缓存和嵌套上游仓库。
- [x] 增加 `make test` 与 `make audit RESULT=...` 入口。
- [x] 固定基准客户端 `requests` 依赖。
- [x] 增加结果包审计器，校验服务配置、W/E/R/P 路径、命中条件、TTFT 比值和计数器增量。
- [x] 正式基准要求传入 40 位 SGLang commit SHA。
- [x] 离线测试 14 项通过（2026-10-26 由 CPU-only CI 持续验证）；真实 GPU 基准已于
  2026-10-26 运行并通过审计。
- [x] 2026-08-28（P0-1）：审阅全部未跟踪文件；`.gitignore` 覆盖 `.venv/`、`models/`、
  `results/`、`third_party/`、`__pycache__` 已确认完整；完成根级初始本地提交，
  未建远程、未推送（远程归属待用户决定）。
- [x] 2026-08-28（P0-2）：确定 SGLang 构建基线 `6afee75f918f3d59bdae7d619ba26b0ca22b1354`
  （third_party 浅克隆），Python 3.12.3 与安装方式（uv + editable）记录于
  [`bench/repro-31600/ENVIRONMENT.md`](bench/repro-31600/ENVIRONMENT.md)。
- [x] 2026-08-28（P0-3）：用 uv 创建隔离客户端环境并安装 `requests==2.31.0`；
  `Makefile` 改为自动优先使用 `.venv/bin/python`；`make test` 14 项在隔离环境通过，
  零 Python 字节码写入。
- [x] 2026-08-30：目录整理——`kv-tiering/` 摊平至根目录（docs/bench/patches 上提），
  贡献草稿归入 `contrib/minisgl/` 并补状态 README，根 README 与 kv-tiering README 合并
  为一本；仅本地提交，未推送。
- [x] 2026-10-26：完成并审计单卡 L2 基线（WSL2 / RTX 3060 / Qwen2.5-0.5B，
  6 轮，R/P 中位比 0.215）。定位 WSL2 `cudaHostRegister` 地址非恒等导致 HiCache
  回载 illegal access，按上游 PR #43375 应用本地补丁并保存补丁哈希；失败运行与
  指针诊断一并留档。证据：
  [`bench/repro-31600/evidence/2026-10-26-wsl2-l2-baseline/`](bench/repro-31600/evidence/2026-10-26-wsl2-l2-baseline/)。

## 后续任务

### P0：版本与环境可追溯性

- [x] 审阅当前未跟踪文件，确认根级 Git 初始内容和远程仓库归属。（2026-08-28 完成）
  - 验收：明确保留的文件、忽略的上游目录和结果目录；只在用户要求时暂存、提交或推送。
- [x] 选择一个干净且明确的 SGLang commit，记录源码路径、commit、Python 版本、镜像或
  安装方式。（2026-08-28 完成，见 `bench/repro-31600/ENVIRONMENT.md`）
  - 验收：启动命令中的服务来源与基准参数中的 `--sglang-commit` 一致，禁止只记录
    `latest` 或未标记的 `main`。
- [x] 创建隔离的基准客户端环境并按 `bench/repro-31600/requirements.txt`
  安装依赖。（2026-08-28 完成；uv venv + `requests==2.31.0`；`make test` 已改为
  自动优先使用 `.venv`）
  - 验收：`make test` 在隔离环境中通过，且不写入 Python 字节码。

### P1：本机服务与正确性门禁

> 状态（2026-10-26）：已解除阻塞并完成。原 1.5B BF16 在 Windows 桌面占用
> ~1.97 GB 显存后无法为 KV cache 留出最低预算；改用同家族 0.5B BF16 后服务、
> 健康检查、配置校验、dry-run 与正式运行均完成。SGLang 旧 commit 在 WSL2 上
> 存在 host 指针非恒等问题，已按未合入的上游 PR #43375 打本地补丁并记录。

- [x] 选择适配 RTX 3060 Laptop 6GB 的模型并记录路径、权重 dtype 和上下文长度。
  - 实际：`~/models/Qwen2.5-0.5B-Instruct`（BF16，988,097,824 B，sha256 记录于
    `ENVIRONMENT.md`）；1.5B 原定模型保留但未用于本次运行。
  - 验收：模型路径、GPU 型号、驱动和启动参数可复核；不把模型下载或云 GPU 费用默认纳入本地任务。
- [x] 用 `run_server.sh` 启动 HiCache 单卡服务，检查 `/health`、`/server_info`、
  `/model_info` 和 `/metrics`。
  - 验收：TP/DP/PP/attention CP 均为 1，启用 hierarchical cache、cache report、
    metrics 和 `write_through`，未启用 speculative decoding 或 L3 storage。
- [x] 先运行 `workload.py --dry-run`，再用小规模参数做服务 smoke test。
  - 验收：SSE 有正常结束事件和输出 token，token 数、cache namespace 和服务配置均通过门禁。

### P2：单卡 L2 证据闭环

- [x] 使用固定的 SGLang commit 和模型运行单卡 L2 微基准，保存完整 JSON 结果包。
  - 运行：commit `6afee75f9...` + 本地 PR #43375 补丁；6 轮；结果包
    `evidence/2026-10-26-wsl2-l2-baseline/results.json`。
- [x] 用 `make audit RESULT=results/results-<UTC>.json` 审计结果。
  - 验收：结果为 `status=complete`；R 的 host 命中率、P 的零命中、backup/eviction/load-back
    counter 增量和配对 TTFT 数据全部通过。
- [x] 编写一次实验报告，包含硬件、软件 commit、模型、完整启动命令、参数、原始结果、
      统计方法、结论和限制。
  - 验收：报告只描述本机本次运行；不把 R/P 比值写成 #31600 复现或通用性能结论。
- [x] 2026-11-05/06：原生 Linux / RTX 4090 五组消融矩阵（均为 commit
  `6afee75f9...`、Qwen2.5-0.5B BF16、`hicache-io-backend` 与 dtype/graph/L3
  单变量切换）：
  - kernel L2 基线：R/P 中位 0.375（24.4 ms vs 65.1 ms），8/8 轮 host 命中
    4223/4224，无需任何补丁；
  - io-backend=direct：R/P 0.988、W 写入 TTFT 中位 1631.9 ms（vs kernel 65.6 ms）；
  - kv fp8_e4m3：device 容量 1,555,940 → 3,111,880 tokens，R/P 0.392；
  - disable-cuda-graph：R/P 0.416、写入慢 22%；
  - storage-backend=file：负结果，8 个 W 前缀未在 L3 索引幸存，status=failed 保留。
  证据均在 `bench/repro-31600/evidence/2026-11-05-linux-rtx4090-*/`；
  工具链偏离项（torch 2.11、sgl-kernel 源码构建 sm_89）已写入各包 README。

### P3：根据数据选择优化方向

- [x] 先检查结果中的 L2 命中率、驱逐量、load-back counter、TTFT 分布和失败原因。
  - 2026-10-26：host 命中 4223/4224；backup 88,625 tokens、eviction 80,304 tokens、
    load-back 25,338 tokens / 311 MB；首个 R 失败根因为 WSL2 host 指针非恒等。
- [ ] 优先候选：L3 prefetch 失败原因的有限枚举与结构化可观测性；先核对上游 `main`
      和重复 issue/PR。
- [ ] 只有在 correctness 与带宽基线建立后，才评估 NUMA 感知、局部性优化或 KV 换出压缩。
- [ ] 只有获得匹配的多卡、EAGLE、L3、并行配置和预算后，才单独搭建 #31600 复现实验。

### P4：上游与作品集交付

- [x] 将已验证的最小问题、复现命令、原始日志、预期/实际行为和有限修复方案整理为上游
  issue/PR 材料（本地证据包已就绪）。
- [ ] 把 WSL2 `cudaHostRegister` 指针非恒等的复现与指针诊断作为 PR #43375 的补充证据；
  公开发布前需所有者确认，并重新核对上游状态与重复工作。
- [ ] 为每个完成的实验保留一张架构图、一条调用链、核心数据结构、可运行命令和面试问题。
- [ ] 上游状态、重复工作和当前 `main` 在公开评论或 PR 前重新核对。
- [ ] 提交和推送必须得到用户明确指示；共享工作区只暂存本任务文件。

## 常用验收命令

```bash
make test
python3 bench/repro-31600/workload.py --dry-run
# 已有 #31600 结果包时，将 RESULT 设为本地 JSON 路径
make audit RESULT="${RESULT:?}"
```

## 暂不执行

- 不从零开发完整 mini 推理引擎。
- 不在没有真实 GPU 结果和审计包时宣称性能提升。
- 不把本机单卡 L2 微基准写成 #31600 完整复现。
- 不默认下载大模型、租用云 GPU、修改 `third_party` 上游源码或发布 PR。
  若为复现上游未合入修复而必须打补丁：保存 patch 与 sha256，在证据中标注
  “基础 commit + 补丁”，并优先在补丁合入后以新 commit 重跑。

---

## 2026-11-20/21 会话（4090 48GB 服务器 + 多代理并行）

### 新增完成

- 硬件稳定性验证 **ALL PASS**（43GiB 图案 + GEMM 25min 零位损坏；D2D 937GB/s）；
  迁移基线 R/P 0.4817（通过区间 0.3–0.5），host 命中 8/8×4223/4224，audit 通过
- 五路桌面分析：上游调研（8 候选 + #36115 教训）、mem_cache 七主题静态 diff、
  bench 依赖面审计、SGLang vs vLLM 对比、main 链路全景（e183c415b）
- **实验 0（main 双臂）**：① salt 归属已修（salted=nosalt=4/6）② staging 饥饿未修
  （host_capacity +14,668，由"静默撤销"变为计数器可见）③ 4× 剂量臂判**结构型**：
  单线程 L3 写积压 → 查询超预算被零记账切断（"索引逐出"初判被证据推翻并留档）
- **#49221 独立复现成立**：burst16 命中跌至串行 28%、shortfall 占未履约 96%、
  池放大 393K 全恢复、buffer_only 全免疫（支持 PR #49226 的修复面）
- 修复设计 F1–F4 + EXP-A/B/C/D 验证方案；F1/F4/F2-a 预实现为可 apply 补丁
  （19 离线测试绿，未经所有者批准不部署）
- PR #36280 复活补丁（动态 14 键导出，4 单测实跑通过）+ 三份上游文案草稿
- 面试材料（数字库/war story×2/vLLM 对比/qa-log/20 问/3 分钟实数故事/决策日志）；
  服务器重建 Runbook + 一键评估脚本 + 跨会话 GPU 锁协议（/data/gpu-coordination/）

### 新增待办（所有者门禁）

- [ ] 上游发布决策：A #49226 证据评论 / B #36280 投递（协调评论→新 PR）/
      C 4× 结构型新 issue（发布前建议重跑 EXP-A 判别臂）
- [ ] F 补丁的 EXP-A/B/C/D GPU 验证与修复前后 A/B 报告（需新 Go）
- [ ] 公开动作前的上游状态复核（main 漂移 / #49226 / #36280 当前状态）
