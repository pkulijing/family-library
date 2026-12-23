# 家庭图书馆 Round 2：NAS 自托管 + Web/PWA

将项目重构为**单容器 NAS 后端 + 移动优先 Web/PWA 前端**，核心入口保持 **ISBN 扫码录入**（不引入大模型视觉识别）。

原有 Round 1 未提交的 Flutter 工程文件已清理，历史文档保留在 `docs/1-Flutter迁移与NLC接入/`。

## 架构概览

- **后端（`server/app/`）**：Python 3.12 + FastAPI + SQLite（WAL 模式）+ `httpx` + `beautifulsoup4`。
- **统一数据目录（`DATA_DIR`）**：
  - `library.db`：藏书主库（`isbn` 设 `UNIQUE` 约束，由 SQLite 强保证去重）
  - `covers/`：入库时自动下载并缓存的封面图（豆瓣图片下载时自动带 `Referer`，避免 403 与链接失效）
- **数据源瀑布流（`ProviderChain`）**：
  1. 本地 SQLite（命中直接返回 `already_exists`，零网络请求）
  2. `isbn.work`（仅当配置 `ISBN_WORK_API_KEY` 时启用，自动排在首位）
  3. 中文 ISBN（`9787` / `9797` 开头）：豆瓣（含评分、标签 `criteria`、简介、封面）→ Open Library
  4. 非中文 ISBN：Open Library（含 `subjects` 标签）→ 豆瓣
  5. 全部未命中或失败时，前端自动降级到手动录入表单（预填 ISBN）
- **前端（`server/static/`）**：零构建原生 HTML/CSS/ES Modules + PWA manifest。
  - 优先使用浏览器原生 `BarcodeDetector`（`ean_13` + 校验位过滤 + 2 秒防抖 + 可选连扫自动入库）
  - 不支持原生引擎时自动回退至本地内置的 `html5-qrcode`
  - 摄像头不可用或使用外接 USB 扫码枪时，随时可通过下方输入框回车查询

## 环境变量

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `DATA_DIR` | `data`（容器内为 `/app/data`） | SQLite 与封面缓存目录 |
| `ISBN_WORK_API_KEY` | 空 | 可选，填写后启用 `isbn.work` 作为主数据源 |
| `DOUBAN_ENABLED` | `true` | 是否启用豆瓣 ISBN 页面解析 |
| `OPENLIBRARY_ENABLED` | `true` | 是否启用 Open Library API（也可在网页「设置」中热配置，SQLite 优先） |
| `OPENLIBRARY_PROXY` | 空 | 可选，Open Library 专用 HTTP 代理地址（如 `http://192.168.1.10:7897`，也可在网页「设置」中热配置） |
| `OPENLIBRARY_CONNECT_TIMEOUT` | `3.0` | Open Library 连接超时秒数（电脑/代理不在线时快速跳过） |
| `REQUEST_TIMEOUT` | `10.0` | 外部请求超时秒数 |
| `DOUBAN_MIN_INTERVAL` | `0.8` | 豆瓣请求最小间隔秒数 |

> **提示**：Open Library 的开关与专用 HTTP 代理可在网页「设置」标签页中热配置并即时生效（持久化到 `data/library.db`，无需修改 Docker Compose 或重启容器），并提供「测试连通」按钮验证代理是否可用；该代理仅作用于 Open Library API 及其封面（含 `archive.org` 重定向），不会影响豆瓣直连。

## 本地开发

```bash
cd server
uv sync
DATA_DIR=../data uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

运行测试：

```bash
cd server
uv run pytest -v
```

## GitHub Actions → 阿里云 ACR 自动构建

无需在阿里云 ACR 控制台绑定 GitHub 代码源/自动构建，直接由 [`.github/workflows/docker.yml`](../../.github/workflows/docker.yml) 在 GitHub Actions 上跑测试、构建 `linux/amd64` + `linux/arm64` 双架构镜像并推送至阿里云 ACR：

`crpi-yv7aerydikiw3lai.cn-beijing.personal.cr.aliyuncs.com/pkulijing-dev/family-library`

在 GitHub 仓库 **Settings → Secrets and variables → Actions** 中添加以下两个 Secrets：

- `ACR_USERNAME`：阿里云 ACR「访问凭证」中的用户名
- `ACR_PASSWORD`：阿里云 ACR「访问凭证」中设置的固定密码

配置完成后执行 `git push`，GitHub Actions 即会自动推送 `:latest` 与 `:sha-<短哈希>` 标签的镜像。

## 极空间 NAS Docker Compose 部署

1. 当前 ACR 仓库已设为**公开**，极空间与 Watchtower 均可匿名拉取，无需配置 ACR 账号密码（推送权限仅保留在 GitHub Actions Secrets）；若以后改为私有，再另行挂载只读 `config.json` 或配置仓库凭据。
2. 在极空间 Docker → Compose → 创建项目（或编辑已有项目），粘贴以下内容并启动/重建（无需上传源码，无需 `build`）：

```yaml
services:
  family-library:
    image: crpi-yv7aerydikiw3lai.cn-beijing.personal.cr.aliyuncs.com/pkulijing-dev/family-library:latest
    container_name: family-library
    ports:
      - "9696:8000"
    volumes:
      - ./data:/app/data
    environment:
      - DATA_DIR=/app/data
      # 可选：填写 isbn.work 的 appKey 后自动成为第一优先级数据源
      # - ISBN_WORK_API_KEY=your_key_here
    labels:
      - "com.centurylinklabs.watchtower.enable=true"
    restart: unless-stopped

  watchtower:
    image: nickfedor/watchtower:latest
    # 如 Docker Hub 拉取较慢，可替换为：ghcr.io/nicholas-fedor/watchtower:latest
    container_name: family-library-watchtower
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
    environment:
      - TZ=Asia/Shanghai
      - GOMAXPROCS=1
      - WATCHTOWER_LABEL_ENABLE=true
      - WATCHTOWER_POLL_INTERVAL=300
      - WATCHTOWER_CLEANUP=true
    healthcheck:
      disable: true
    restart: unless-stopped
```

> **Watchtower 自动更新说明**
> - **镜像选型**：使用持续维护的社区分支 `nickfedor/watchtower`（原版 `containrrr/watchtower` 已归档，在新版 Docker Engine 上可能出现 API 版本兼容报错）。
> - **作用范围**：启用 `WATCHTOWER_LABEL_ENABLE=true` 后仅监控带 `com.centurylinklabs.watchtower.enable=true` 标签的容器（即北京 ACR 上的 `family-library`），不会影响 NAS 上其他容器，也不会每 5 分钟访问 Docker Hub。
> - **低功耗防毛刺**：`healthcheck: { disable: true }` 关闭镜像自带每 30 秒冷启动一次 `/watchtower --health-check` 的健康检查，`GOMAXPROCS=1` 将 Go 运行时限制在单核，避免在 ARM 小核 NAS 上产生高频瞬时 CPU 尖峰，同时保留 5 分钟自动轮询。
> - **安全提醒**：镜像仅打包应用代码，不包含 `./data` 藏书数据、代理或 API Key；公开仓库下 NAS 端无需存放 ACR 固定密码（该密码含 push 权限，仅保留在 GitHub Actions Secrets 即可）。
> - **数据与入口**：Watchtower 触发重建时会先优雅停止旧容器再启动新容器；`./data` 会由 Compose 解析为宿主机绝对路径写入容器元数据，Watchtower 重建时原样复用，SQLite（WAL）与 `covers/` 均不受影响，`tailscale serve --bg 9696` 转发的是宿主机端口也不受影响。
> - **验收检查**：更新 Compose 项目并启动后，查看 `family-library-watchtower` 容器日志，确认出现轮询启动且对 `family-library` 的检查无 `401 Unauthorized` 或 Docker API 报错；之后每次 `git push` 等 GitHub Actions 推送完成 `:latest`，约 5 分钟内会自动拉取并重建（旧镜像由 `WATCHTOWER_CLEANUP=true` 自动清理）。

迁移本地测试数据时，直接把本机 `data/` 目录里的 `library.db` 和 `covers/` 拷贝到 Compose 项目目录下的 `data/` 目录即可；也可以随时在网页「我的书库」点击「导出 JSON」（`GET /api/export`）备份书单。

## Tailscale HTTPS 配置（手机摄像头扫码必需）

Android Chrome 仅在 **HTTPS**（或 `localhost`）下允许网页调用摄像头。在宿主/NAS 上执行：

```bash
tailscale serve --bg 9696
```

并确认手机端 Tailscale App 已开启 **Use Tailscale DNS**，之后打开分配的 `https://<hostname>.<tailnet>.ts.net/` 即可调用后置摄像头扫码并「添加到主屏幕」。
