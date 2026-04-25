# SUMMARY：ISBN 扫码录入 MVP

对应需求 [PROMPT.md](./PROMPT.md)、计划 [PLAN.md](./PLAN.md)。

## 一、开发项背景

「家庭图书馆」希望做成一个微信小程序，能扫书背面 ISBN 把家里的纸质书录进来，配合分类、阅读状态、豆瓣评分等能力。本轮（round 0）只做最小闭环——**扫码 → 联网查到书籍信息 → 存进本地 → 列表能看到**——把工程骨架立起来，后续轮次再迭代功能与数据质量。

## 二、实现方案

### 2.1 关键设计

- **纯前端微信原生小程序**，无后端。WXML/WXSS/JS，不引入 Taro/uni-app。
- **数据层抽象提前到本轮做**：定义 `BookRepo` 接口（`add` / `list` / `getByIsbn` / `has`，全部返回 Promise），本轮只实现 `wx.setStorageSync` 版本，但接口形态对齐未来云开发，调用方零改动可切。
- **ISBN 数据源选 Open Library**：免 AppKey、字段内联返回（不用二次查询）、封面通过 Covers API 拼接。`?default=false` 让无封面时返回 404 而不是 1×1 透明像素，前端 `binderror` 才能触发占位。
- **fallback 即正路**：扫码识别失败、ISBN 查无、网络异常都走「手动输入 ISBN」表单，不当成异常。
- **测试先行（事后补齐）**：services 层是有清晰输入输出契约的纯逻辑，本轮收尾时补上单测，不等下一轮——见 [tests/services/](../../tests/services/)。

### 2.2 开发内容概括

按 PLAN 的 7 步提交粒度落地，对应 git log：

1. 工程脚手架（app.{js,json,wxss}、tabBar、project.config）
2. services 层（[bookRepo.js](../../miniprogram/services/bookRepo.js) + [isbn.js](../../miniprogram/services/isbn.js)）
3. 扫码页完整闭环
4. 列表页 + 空态
5. 手动输入 fallback
6. 真机联调（见下文「局限性」，并非全绿）
7. 单测脚手架 + SUMMARY（本提交）

### 2.3 额外产物

- **Jest 单测脚手架**（[package.json](../../package.json) + [tests/](../../tests/)）：在仓库根目录而非 `miniprogram/` 下，避免污染小程序运行时。`tests/setup/wxMock.js` 提供全局 `wx` 桩——storage 用内存 Map 模拟，`wx.request` 默认抛错强制每个用例显式 stub（避免漏配置时假阳性）。
- **services 单测 14 用例全绿**：`isbn.query` 覆盖正常路径、多作者拼接、字段缺失降级、查无 null、封面 URL 形态、HTTP 非 200、非 JSON、`wx.request` fail；`bookRepo` 覆盖增删查、重复拦截、空存储降级、list 返回数组隔离。
- [docs/DEVTREE.md](../DEVTREE.md)：项目开发树初始骨架。

## 三、局限性

1. **Open Library 中文书覆盖率几乎为零（实测确认）**。本轮真机测试结果：英文原版扫几本都成功，中文书一本都没命中。PLAN 里只是预估「~75% 覆盖、字段拼音化」，实际比预估更糟。**这让 round 0 在中文家庭场景下基本不可用**——它只验证了工程链路的正确性，没解决核心场景的数据问题。
2. **Open Library 在国内手机网络不可达**。真机直连 `openlibrary.org` 报 `request:fail -102:net::ERR_CONNECTION_REFUSED`（TCP RST，GFW 干扰），需要翻墙才能跑通。Mac 上走代理一切正常，掩盖了这个问题。
3. **OL 字段质量参差**：命中的书也常常出版日期只精确到年、出版社/作者拼音化或带译者。
4. **未做 SUMMARY 之外的功能**：阅读状态、分类、编辑/删除、详情页、豆瓣评分、多抓鱼、云端同步、用户系统全部未做（PROMPT 显式 Out of Scope）。
5. **真机白名单未配置**：当前依赖测试号 AppID + 真机调试模式豁免，正式场景需注册个人 AppID 并把两个 OL 域名加进 request 合法域名白名单。

## 四、后续 TODO

- **round 1 数据源专项**（直接回应局限性 1 + 2）：找一个**国内手机能直连**且**中文书命中率高**的源。候选：聚合数据 ISBN API（注册 AppKey、HTTPS、国内 CDN）、data.isbn.work、豆瓣第三方镜像。原 OL provider 可降级为带代理时的 fallback。需在 services 层引入 `services/isbnProviders/` 目录承载多 provider + fallback 链——这是 PLAN 里就预留过的扩展点。
- **阅读状态字段 + 标签 / 分类**：愿景里的核心交互之一，下一轮或下下轮。
- **编辑 / 删除条目**：MVP 故意没做，后续补。
- **书籍详情页**：列表点进去看完整信息（含豆瓣评分回显的位置）。
- **豆瓣评分 / 多抓鱼回收价**：需单独调研可行方案（官方 API 都已下线）。
- **云端同步**：把 `BookRepo` 加 `CloudRepo` 实现并接入云开发。
- **真机白名单配置**：等切到正式 AppID 时再做。
