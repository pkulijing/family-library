# PLAN：ISBN 扫码录入 MVP

对应需求：[PROMPT.md](./PROMPT.md)

## 一、整体架构

单端纯前端微信原生小程序，无后端。扫码 → 查 ISBN → 写本地存储 → 列表展示。

```
[扫码页 scan] --(isbn)--> [ISBN 服务 services/isbn.js] --HTTPS--> [第三方 ISBN API]
                                                                          |
                                                                          v
[列表页 list] <-(books)-- [仓储抽象 services/bookRepo.js] --> [本地实现 storageRepo (wx.setStorage)]
                                                              ^
                                                              |
                                                              (后续轮次会新增 cloudRepo 实现，调用方不变)
```

## 二、技术与外部依赖决策

### 2.1 ISBN 数据源

**MVP 选用**：Open Library `/api/books` 端点，无需 AppKey。

```
GET https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data
```

返回内联字段（title / authors / publishers / publish_date 等），不用二次查询。

**封面 URL** 单独通过 Covers API 构造（不需要鉴权）：
```
https://covers.openlibrary.org/b/isbn/{isbn}-M.jpg
```
没封面时返回 1×1 透明像素或 404，前端用 `binderror` 兜底（显示占位图）。

**请求头**：按 OL 礼仪建议带 User-Agent 标识，享受 3× 速率额度：
```
User-Agent: family-library-mvp/0.1 (round-0)
```

#### 已知数据质量问题（接受为 MVP 取舍）

实测样本表现：
- 中文书覆盖率约 75%（4 本经典里命中 3 本，命中数据少则全英拼音、多则有原文中文）
- 出版社/作者字段不一致，有时是中文、有时是拼音音译、有时混入译者
- 出版日期常常只精确到年

**MVP 不修这些问题**，让它们暴露出来推动下一轮「数据源专项」。

#### 抽象层与下一轮接驳

`services/isbn.js` 暴露统一入口：

```js
/**
 * @param {string} isbn
 * @returns {Promise<BookMetadata | null>} 查不到返回 null
 */
async function query(isbn) { ... }
```

下一轮做数据源专项时新增 `services/isbnProviders/` 目录承载多个 provider（OL / data.isbn.work / 聚合数据），并在此处加 fallback 链。本轮**只有一个 OL provider**，写在 `isbn.js` 里即可，不做过早抽象。

### 2.2 存储抽象

定义 `BookRepo` 接口，本轮只实现 `LocalStorageRepo`，后续轮次可加 `CloudRepo`，调用方零改动。

接口（JSDoc 形式约束，无 TS）：

```js
// services/bookRepo.js
/**
 * @typedef {Object} Book
 * @property {string} isbn         - 13 位 ISBN
 * @property {string} title
 * @property {string} author
 * @property {string} publisher
 * @property {string} publishDate
 * @property {string} cover        - 封面 URL
 * @property {number} scannedAt    - 录入时间戳（ms）
 */

/** @returns {Promise<void>} */
async function add(book) {}
/** @returns {Promise<Book[]>} 按 scannedAt 倒序 */
async function list() {}
/** @returns {Promise<Book | null>} */
async function getByIsbn(isbn) {}
/** @returns {Promise<boolean>} 是否已存在该 ISBN */
async function has(isbn) {}
```

**实现选择**：本轮实现 `localRepo.js`，底层 `wx.setStorageSync('books', [...])`。

为什么选 sync 而不是 async？藏书规模个人级（最多几千本），全量读写 KB 级，sync 简单；接口仍返回 Promise 以便未来切云端时不破坏调用方。

### 2.3 扫码

`wx.scanCode({ scanType: ['barCode'], onlyFromCamera: true })`。识别失败或用户主动放弃时，提供「手动输入 ISBN」入口。

## 三、目录结构

```
family-library/
├── miniprogram/
│   ├── app.js                  # 全局逻辑（暂时为空）
│   ├── app.json                # 页面注册、tabBar 配置
│   ├── app.wxss                # 全局样式
│   ├── pages/
│   │   ├── scan/               # 扫码页（首页 / tabBar）
│   │   │   ├── scan.js
│   │   │   ├── scan.json
│   │   │   ├── scan.wxml
│   │   │   └── scan.wxss
│   │   └── list/               # 藏书列表页（tabBar）
│   │       ├── list.js
│   │       ├── list.json
│   │       ├── list.wxml
│   │       └── list.wxss
│   ├── services/
│   │   ├── isbn.js             # ISBN 查询服务（封装 fetch + 错误处理）
│   │   └── bookRepo.js         # 仓储抽象 + 本地实现
│   └── utils/
│       └── format.js           # 日期等小工具（如有需要）
├── project.config.json         # 微信开发者工具项目配置
├── project.private.config.json # 个人配置（gitignore）
├── sitemap.json
├── .gitignore
├── README.md
├── CLAUDE.md
└── docs/
    └── 0-ISBN扫码MVP/
        ├── PROMPT.md
        ├── PLAN.md
        └── SUMMARY.md          # 完工后写
```

## 四、关键流程设计

### 4.1 扫码 → 录入

```
[扫码页]
   |
   |  点击「扫一扫」按钮
   v
wx.scanCode({ scanType: ['barCode'] })
   |
   |  得到 result.result（ISBN 字符串）
   v
bookRepo.has(isbn)?
   ├── true  → toast「这本书已在藏书里」
   └── false → isbnService.query(isbn)
                 ├── 成功  → 弹确认面板（封面 + 书名 + 作者）→ 用户确认 → bookRepo.add(book) → toast「已录入」
                 ├── 查无  → 弹「未找到该 ISBN，是否手动补全？」→ 跳手动表单
                 └── 网络错误 → toast「网络异常，请重试」
```

### 4.2 列表页

`onShow` 时调 `bookRepo.list()` 重拉数据（保证扫码录入后切回看到最新）。空态显示「还没录入任何书，去扫一本？」。每个 item 显示封面 + 书名 + 作者 + 出版社。

### 4.3 手动输入 fallback

简单 `<input>` 让用户手动输 13 位 ISBN，校验位数后走相同的 `isbnService.query` 流程。

## 五、实现步骤（提交粒度）

每一步对应一次提交，便于回滚和 review。

1. **小程序工程脚手架**：`app.js/json/wxss`、`project.config.json`、tabBar 配置（两个 tab：扫码、藏书）、`.gitignore`（含 `project.private.config.json`、`miniprogram_npm/`）
2. **services 层**：`bookRepo.js`（含 LocalStorageRepo 实现）+ `isbn.js`（含 OL provider）。两个 service 自带最小 demo log，可在开发者工具 console 验证
3. **扫码页**：完整扫码 → 查询 → 确认 → 录入闭环；不含手动 fallback
4. **列表页**：完整渲染逻辑 + 空态
5. **手动输入 fallback**：补齐异常路径
6. **真机/开发者工具联调**：跑通三本不同书的录入。修复发现的问题
7. **写 SUMMARY.md**：总结本轮，准备进 round 1

## 六、验收清单（对应 PROMPT 验收标准）

- [ ] 微信开发者工具能加载并运行项目
- [ ] 在扫码页对准书背面 ISBN 条码，能识别
- [ ] 识别后能拉到书名/作者/封面，确认后写入藏书
- [ ] 切到列表页，看得到刚扫的书
- [ ] 关掉小程序重开，列表数据还在
- [ ] 重复扫已存在的书会被拦
- [ ] ISBN 查无时能走手动补全

## 七、本轮已知遗留（明确不做，下一轮）

- **ISBN 数据源专项**：OL 中文书命中率 ~75%、字段拼音化是已知问题。下一轮加多 provider + fallback（候选：data.isbn.work 注册版、聚合数据云函数版）
- 阅读状态字段 / 标签 / 分类
- 编辑、删除条目
- 书籍详情页
- 豆瓣评分回显（需调研可行方案）
- 多抓鱼回收价（需调研）
- 数据云端同步（需把 BookRepo 加 CloudRepo 实现 + 接入云开发）
- 用户系统、分享

## 八、风险与开放问题

| 风险 | 影响 | 缓解 |
|------|------|------|
| OL 中文数据全拼音 / 不完整 | 列表里出现「Hong lou meng」这类拼音条目 | MVP 接受。下一轮数据源专项解决 |
| OL 命中率 ~75% | 25% 的书查无 | 手动输入 fallback 是录入正路，不是异常 |
| 微信请求合法域名白名单需备案小程序 AppID | 真机调试受阻 | 开发者工具勾选「不校验合法域名」可先调起来；上真机时配 `openlibrary.org`、`covers.openlibrary.org` 进 request 合法域名 |
| 扫码识别条码识别率 | 用户体验 | 同上，手动输入 fallback |

**待用户确认/提供**：

- 是否已有个人小程序 AppID？没有的话，开发期可以先用「不校验合法域名」勾选项跑起来；上真机前再注册和配置
