# Agent Note: kvtier 采用 MIT 许可证

Status: implemented

## Problem

仓库公开但没有 LICENSE，默认不等于允许复制、修改或再分发；这会阻碍引用、复用和上游协作。

## Decision

仓库采用 MIT License，版权行写为 `kvtier Contributors`。MIT 与本仓群既有公开系统项目保持一致，授权文本短、复用门槛低。

## Alternatives considered

- Apache-2.0：专利授权更明确，适合大型上游协作；但当前仓库仍以轻量研究和复用为主，用户已选择统一 MIT。
- 继续不加许可证：保留所有权利的默认状态最保守，但会让公开仓的合法复用边界不清。

## Consequences

收益是访客和潜在协作者可以明确复制、修改与再分发；代价是 MIT 对专利和商标没有额外承诺，后续若项目变成大型上游依赖可再评估。

## Verification

- `LICENSE` 位于仓库根目录。
- 2026-12-08 本地提交前检查 `git diff --check`。
