# Agent Note: 笔记治理工具瘦身——单脚本零依赖、归档去封印

Status: implemented

## Problem

8 仓复制的 62 个 TS 校验与归档脚本约 7.5k 行已经分叉，本仓也承担了多份重复维护成本。校验依赖未写入 devDependencies 的 npx tsx，运行结果取决于 npx 缓存和网络，缺少可锁定复现。归档封印 machinery 在全工作区只服务过 2 篇笔记，成本与实际使用明显错配。

## Decision

校验合并为单脚本、零依赖的 scripts/verify-notes.mjs，检查规则不变，存量笔记原样通过。删除归档 CLI、封印校验、锚点体检与 manifest，归档改为手工 git mv 的冻结惯例，skill 文档同步减薄。决策母版在 portfolio 仓同名笔记（2026-12-20），本仓按母版字节级复制 verify-notes.mjs 与 write-notes-like-deepseek skill。
本仓分叉版归档脚本不保留差异，按同一母版整体替换。

## Alternatives considered

- 把 tsx 写入 devDependencies 并加锁是最小修复，但会保留 machinery 体量与低频归档封印，故不采用。
- 集中分发单一 canonical 脚本能根除复制漂移，却引入版本同步和跨仓依赖的新维护面，故不采用。
- 废弃笔记体系最轻，但笔记本身对跨仓决策追溯仍有价值，故不采用。

## Consequences

收益是治理脚本从 982 行 TypeScript 降为约 230 行零依赖 JavaScript，离线可复现且不再需要 tsx。代价是归档失去机械封印、冻结靠纪律，且脚本仍以每仓一份复制的方式存在。若协作者增多、归档被篡改或脚本再次分叉，应重访集中分发或机械保护。
