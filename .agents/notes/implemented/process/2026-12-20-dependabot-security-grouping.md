# Agent Note: Dependabot 保持 security-only，并按生态合并安全更新

Status: implemented

## Problem

2026-12-20 复核到本仓有 1 个打开的 Dependabot PR：`requests`
2.31.0→2.33.0，路径为 `bench/repro-31600/`。仓库没有
`dependabot.yml`，PR 尾部明确写着可通过 Security Alerts 页面禁用
“automated security fix PRs”，说明它是 security update 而非普通
version update。当前数量虽小，但无分组配置时，未来每个 Python/GitHub
Actions 供应链安全公告都会单独开 PR，形成与证据仓低维护频率不匹配的
持续噪音。

## Decision

新增 `.github/dependabot.yml`：

1. 覆盖现有依赖面：pip `/bench/repro-31600` 与 GitHub Actions `/`。
2. `open-pull-requests-limit: 0` 禁用普通 version updates；安全更新不受
   该限制影响，保持 security-only。
3. 每个生态设置 `applies-to: security-updates`、`patterns: ["*"]` 的
   单一分组，让同生态可用安全修复合并为一个分组 PR。
4. `schedule.interval` 采用 monthly；由于 version updates 已禁用，它
   不是噪音来源，只是 Dependabot 配置必填项与将来重访时的低频率默认值。
5. 现有 `requests` 安全 PR 先等待 Dependabot 识别分组配置；未重组时按
   人工核验路径处理。该 PR diff 只把 `bench/repro-31600/requirements.txt`
   中直接依赖从 2.31.0 提到 2.33.0，且 CI 与 verify-notes 均绿，因此直接
   squash merge，不等待低风险积压继续占用队列。
6. 合并后 Dependency Graph 出现两组 alerts：当前路径
   `bench/repro-31600/requirements.txt` 的 #1–#3 已自动 fixed；历史路径
   `kv-tiering/bench/repro-31600/requirements.txt` 的 #4–#6 仍 open。
   后者绑定的顶层目录在当前默认分支不存在，是仓库历史布局留下的重复/陈旧
   快照；以 `inaccurate` 解除，并在 dismissal comment 中写明当前路径 alerts
   已 fixed。不是把未修复风险标成可接受。

## Alternatives considered

- **维持无配置现状** — 当前只有 1 个 PR，表面成本最低；但配置缺失时
  未来安全公告仍逐个开 PR，且 benchmark 客户端依赖是真实网络供应链，
  否决。
- **直接关闭 Dependabot 安全修复** — PR 噪音最低；但 `requests` 直接
  参与基准客户端 HTTP/SSE 采集，关闭安全修复只是把风险移出视野，否决。
- **启用 monthly version updates** — 可规律保持依赖新鲜；但本仓基准
  证据强调冻结与低噪音，普通版本追逐不是当前需求，否决。
- **手工合并/关闭 requests，不写配置** — 能清掉当前唯一积压；但无法
  约束未来 security updates 的开 PR 形态，问题会复发，否决。
- **保留历史路径重复 alerts** — 能避免任何安全 alert 被人工解除；但 open
  计数会持续把已修复问题显示成未修复，且路径在当前默认分支不存在，保留
  只会制造错误信号，否决。
- **把历史路径 alerts 标为 tolerable_risk** — 操作更轻；但风险并非“存在但
  可接受”，而是同一依赖在当前路径已修复、历史快照重复，理由不准确，否决。

## Consequences

- **收益**：普通依赖追逐保持关闭；安全修复仍保留，并尽量按生态合并为
  一个 PR，符合证据仓低维护频率。
- **代价**：分组 PR 的 blast radius 比单依赖 PR 大；若组内一个依赖
  破坏测试，整组需要拆分或逐案处理。
- **已知上限**：Dependabot 何时重组既有 PR 由 GitHub 服务端决定，仓内
  配置不能保证既有 `requests` PR 立即消失；若替代分组 PR 未出现，需要
  手工逐案处理而不是静默关闭。
- **重访条件**：分组 PR 长期红、安全修复延迟不可接受，或 benchmark
  客户端依赖面扩大时，重访是否恢复 targeted/monthly version updates。

## Verification

- `python3` + PyYAML 可解析 `.github/dependabot.yml`；配置包含 2 个
  update 块，均为 `open-pull-requests-limit: 0` 且含 security-only 分组。
- `npm run verify-notes` 通过。
- 现有 PR 证据：`gh pr view 1 -R holtwood-systems/kvtier` 显示
  `requests` 2.31.0→2.33.0，正文含 “automated security fix PRs” 提示。
- PR #1 squash merge 为 `d6bb32a` 后，master 的 CI、Verify Agent Notes 与
  Dependency Graph run 均 success。
- 合并后 `gh api /repos/holtwood-systems/kvtier/dependabot/alerts` 显示：
  当前路径 alerts #1–#3 为 fixed；历史路径 alerts #4–#6 以 `inaccurate`
  解除。最终 state 为 3 fixed + 3 dismissed，open alert 为 0。
