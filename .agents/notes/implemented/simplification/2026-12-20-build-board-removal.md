# Agent Note: 删除 build-board.ts——从未可运行的死工具

Status: implemented

## Problem

`scripts/build-board.ts`（235 行笔记看板 HTML 生成器）随 2026-09-27 笔记体系
引入，但实证确认它**从未处于可运行状态**：脚本运行第一步要求模板
`assets/agent-notes-board.html`，而 `assets/` 目录不在仓中，`git log --all`
显示该模板从未进入 git 历史——任何 clone 中运行都直接以
"Template not found" 退出。引入三个月来无生成物入库、无笔记或文档引用。
同时它是全工作区治理瘦身后最后一个 `npx tsx` 未锁定依赖使用点。

## Decision

删除 `scripts/build-board.ts` 与 package.json 中 `init-board`/`bundle-board`
两个死脚本。不转为 .mjs、不修复——给一个零使用的坏工具抛光没有价值；
git 历史完整保留，未来若真需要看板功能，正确路径是找回模板、补交、
重建，而非维护当前的死代码。

## Alternatives considered

- **转为零依赖 .mjs 保留**——消除 tsx 但保留一个模板缺失、无法运行、
  无人使用的工具，转换工时纯浪费，否决。
- **保留原样**——死代码 + 死脚本入口 + 最后一个 npx tsx 未锁定点，
  与全工作区刚完成的瘦身方向直接冲突，否决。

## Consequences

- **收益**：kvtier scripts/ 收敛到单一 verify-notes.mjs；全工作区
  `npx tsx` 使用点清零；package.json 不再宣传两个必然失败的命令。
- **代价与已知上限**：若模板仍在某台机器的未提交目录且看板功能被重新需要，
  需从 git 历史恢复脚本并补交模板——恢复成本低，风险可忽略。

## Verification

删除前实测：`node --experimental-strip-types scripts/build-board.ts --init`
以 "Template not found" 退出非零，确认死工具断言；删除后
`node scripts/verify-notes.mjs` 通过，package.json 无 tsx 引用残留。
