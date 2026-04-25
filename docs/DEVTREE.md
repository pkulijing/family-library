# 开发树

## 分类图例

| 图标 | 类型 | 说明 |
|------|------|------|
| 🌱 | 初建 | 某功能域首次从零建立 |
| ✨ | 功能 | 扩展用户可感知的能力 |
| 🐛 | 修复 | 纠正缺陷或回归 |
| 🏗️ | 重构 | 内部结构改善，用户行为不变 |
| 📦 | 工程 | 打包/CI/分发/工具链 |
| 🔬 | 探索 | 调研，可能被搁置 |

## 可视化

```mermaid
%%{init: {'flowchart': {'rankSpacing': 30, 'nodeSpacing': 20}}}%%
graph TD
  classDef genesis  fill:#d4edda,stroke:#28a745,color:#155724,font-weight:bold
  classDef feature  fill:#cce5ff,stroke:#0d6efd,color:#003d8f,font-weight:bold
  classDef bugfix   fill:#f8d7da,stroke:#dc3545,color:#721c24,font-weight:bold
  classDef refactor fill:#fff3cd,stroke:#ffc107,color:#664d03,font-weight:bold
  classDef infra    fill:#e2d9f3,stroke:#6f42c1,color:#3d1a78,font-weight:bold
  classDef research fill:#e2e3e5,stroke:#6c757d,color:#383d41,font-weight:bold
  classDef epic     fill:#f8f9fa,stroke:#adb5bd,color:#495057,font-weight:bold,font-size:15px

  ROOT["家庭图书馆"]:::epic
  intake["录入与查看"]:::epic
  ROOT --> intake
  intake --> mvp

  subgraph mvp["✅ ISBN 扫码 MVP"]
    direction TB
    N0["🌱 0 · ISBN 扫码 MVP"]:::genesis
  end
```

## 节点索引

> 最后更新：2026-04-26 | 共 1 轮

| # | 名称 | 类型 | 所属 Epic | 一句话描述 |
|---|------|------|----------|-----------|
| 0 | ISBN 扫码 MVP | 🌱 初建 | ISBN 扫码 MVP | 微信小程序工程脚手架 + 扫码 → Open Library 查询 → 本地存储 → 列表展示的最小闭环 |

## Epic 结构

（此区块由作者维护。在此用 Markdown 标题层级定义目标树。叶 Epic 包含「状态」（已完成 / 进行中 / 已放弃）与「轮次」（逗号分隔的开发项编号列表）字段；非叶 Epic 仅作为分组节点。完整规范见 `~/.claude/skills/devtree/SKILL.md`。）

### 录入与查看

#### ISBN 扫码 MVP

- 状态：已完成
- 轮次：0
