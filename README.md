# 家庭图书馆

自托管家庭藏书管理系统（Python FastAPI + SQLite + Web/PWA），部署在家里 NAS 上并通过 Tailscale HTTPS 访问，核心入口为 **ISBN 扫码录入**。

## 核心能力

- **ISBN 扫码录入**：手机浏览器优先调用原生 `BarcodeDetector`（回退 `html5-qrcode`），支持防抖、补光灯与连扫自动入库；也支持外接扫码枪和手动录入。
- **多数据源瀑布流**：本地 SQLite（零网络命中）→ 可选 `isbn.work` → 豆瓣（含评分、标签、简介、封面） / Open Library。
- **本地封面与数据持久化**：所有书目与封面图统一保存在 `DATA_DIR`（`library.db` + `covers/`），支持 JSON 一键导出备份。
- **分类筛选**：支持关键词搜索、阅读状态、书架位置与标签（自动提取豆瓣 `criteria` / Open Library `subjects`，并支持自由增删）组合筛选。

## 快速开始

```bash
cd server
uv sync
DATA_DIR=../data uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

部署、GitHub Actions → 阿里云 ACR 自动构建、极空间 Docker Compose 与 Tailscale HTTPS 配置见 [docs/2-NAS自托管架构/README.md](docs/2-NAS自托管架构/README.md)。

## 许可证

pkulijing 的原创代码、配置和文档采用 [MIT + NO CLAUDE (MITNC-1.0)](LICENSE)。第三方内容沿用各自的许可。内置的 `server/static/vendor/html5-qrcode.min.js` 沿用上游许可。
