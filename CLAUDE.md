# 家庭图书馆

自托管家庭藏书管理系统：**FastAPI + SQLite（WAL）+ 零构建 Web/PWA**，部署在家里 NAS 上，通过 Tailscale HTTPS 在手机与电脑浏览器中使用，主入口为 **ISBN 扫码录入**。

## 目录结构

- `server/app/`：FastAPI 后端（`config.py`、`isbn.py`、`models.py`、`db.py`、`routers/`、`services/cover_store.py`、`services/providers/`）
- `server/static/`：Web/PWA 前端（原生 HTML/CSS/ES Modules + `vendor/html5-qrcode.min.js`）
- `server/tests/`：pytest 单元测试与 fixtures
- `Dockerfile` / `docker-compose.yml` / `.github/workflows/docker.yml`：多架构容器构建与阿里云 ACR 发布
- `data/`（gitignored）：运行时 SQLite 数据库与封面缓存目录
- `docs/`：各轮次需求与架构演进记录（Round 0 微信小程序与 Round 1 Flutter 文档保留作为历史记录）

## 常用命令

```bash
# 运行测试
uv run --directory server pytest -v

# 本地开发启动
DATA_DIR=../data uv run --directory server uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## 开发流程

遵循「需求 - 计划 - 执行 - 总结」开发模式，文档记录见 [docs/](docs/)。
