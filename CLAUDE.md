# 家庭图书馆

微信小程序：扫 ISBN 管理家庭藏书，支持分类与阅读状态标记，集成豆瓣评分。

## 目录结构

```
family-library/
├── miniprogram/             # 小程序源码根目录（project.config.json 中的 miniprogramRoot）
│   ├── app.{js,json,wxss}   # 全局入口、页面注册、tabBar、全局样式
│   ├── pages/
│   │   ├── scan/            # 扫码页（tabBar 1）
│   │   └── list/            # 藏书列表页（tabBar 2）
│   ├── services/            # 业务服务层（ISBN 查询、藏书仓储抽象）
│   └── utils/               # 通用工具
├── project.config.json         # 工程配置（共享，提交到 git）
├── project.private.config.json # 个人配置（gitignore，含 urlCheck=false 等）
├── sitemap.json
└── docs/                       # 开发文档（每轮一个 N-xxx 子目录）
```

## 开发注意事项

- **微信开发者工具打开方式**：用工具的「导入项目」选 `family-library` 根目录。无个人 AppID 时选「测试号」即可
- **请求合法域名**：开发期 `project.private.config.json` 已设 `urlCheck: false`；上真机前需在小程序管理后台把 `openlibrary.org` 与 `covers.openlibrary.org` 加入 request 合法域名白名单
- **本地存储**：藏书数据存于 `wx.setStorageSync('books', ...)`，对应抽象层在 [miniprogram/services/bookRepo.js](miniprogram/services/bookRepo.js)
- **ISBN 数据源**：当前唯一 provider 是 Open Library，实现在 [miniprogram/services/isbn.js](miniprogram/services/isbn.js)。已知中文覆盖率 ~75%、字段可能拼音化，下一轮做数据源专项
- **每轮开发节奏**：参见全局 CLAUDE.md 中的「需求 - 计划 - 执行 - 总结」四步，每轮文档放 `docs/N-中文描述/`
