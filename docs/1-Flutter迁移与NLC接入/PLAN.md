# Round 1 实现计划

对应需求文档 [PROMPT.md](./PROMPT.md)。

## 1. 技术选型决策

| 维度 | 选型 | 理由 |
|---|---|---|
| Flutter SDK | stable channel | snap 默认 |
| 状态管理 | `flutter_riverpod` 2.x | 现代、类型安全；`AsyncNotifier` 天然适合"扫码 → 加载 → 结果"三态。**不上 codegen**（首次 Flutter 项目，少一层学习成本） |
| 本地存储 | `drift` 2.x + `sqlite3_flutter_libs` + `path_provider` | SQLite 之上的类型安全包装层；ISBN PRIMARY KEY 由 storage 层强制唯一；内置 `.watch()` 反应式查询；codegen 出来的 Dart API 编译期检查 schema |
| HTTP 客户端 | `dio` 5.x | 自动跟随 302（豆瓣需要）、header 控制干净 |
| HTML 解析 | `html`（Dart 官方） | 标准选择，DOM API |
| 条码扫描 | `mobile_scanner` 5.x | MLKit 实现，活跃维护 |
| 图片缓存 | `cached_network_image` | 支持自定义 header（豆瓣 CDN 必须带 Referer），自动磁盘缓存 |
| 路由 | Flutter `Navigator` 1.0 | 4-5 个页面，go_router 杀鸡 |
| Android minSdk | 21（Android 5.0） | mobile_scanner 最低要求 |
| Android targetSdk | 34（Android 14） | 当前主流 |

**不引入**：freezed、json_serializable、go_router、bloc、hive、isar、uuid——都是当前规模用不到的复杂度。`hive` 因无 putIfAbsent / 无事务，不适合需要 storage 层强制唯一性的场景，明确否决。

## 2. 目录结构

```
family-library/
├── lib/
│   ├── main.dart                            # 入口：初始化 AppDatabase、ProviderScope、Navigator
│   ├── db/
│   │   ├── tables.dart                      # drift 表定义（Books）
│   │   ├── app_database.dart                # drift @DriftDatabase 类
│   │   └── app_database.g.dart              # codegen 产物（drift_dev）
│   ├── services/
│   │   ├── nlc_service.dart                 # NLC OPAC 爬虫
│   │   ├── douban_cover_service.dart        # 豆瓣封面 URL 提取
│   │   └── book_repository.dart             # drift 封装（CRUD + watch）
│   ├── providers/
│   │   ├── repository_providers.dart        # bookRepositoryProvider 等
│   │   ├── books_provider.dart              # 响应式藏书列表
│   │   └── isbn_lookup_provider.dart        # AsyncNotifier，封装"查本地→拉远程"
│   ├── pages/
│   │   ├── home_page.dart                   # 底部 Tab 容器（扫码 / 列表）
│   │   ├── scan_page.dart                   # Tab 1：摄像头 + 防抖
│   │   ├── list_page.dart                   # Tab 2：藏书列表
│   │   ├── manual_entry_page.dart           # 手动录入
│   │   └── book_detail_page.dart            # 详情 + 删除
│   └── widgets/
│       ├── book_card.dart                   # 列表条目
│       ├── book_cover.dart                  # 封面图（带 Referer header / 占位）
│       ├── confirm_book_sheet.dart          # 扫码后的确认底部弹层
│       └── empty_state.dart
├── test/
│   ├── services/
│   │   ├── nlc_service_test.dart
│   │   ├── douban_cover_service_test.dart
│   │   └── book_repository_test.dart        # 用 NativeDatabase.memory()
│   ├── providers/
│   │   └── isbn_lookup_provider_test.dart
│   └── fixtures/
│       ├── nlc_9787115611833.html           # 真实抓取保存
│       ├── nlc_not_found.html
│       └── douban_9787115611833.html
├── android/app/src/main/
│   ├── AndroidManifest.xml                  # CAMERA / INTERNET 权限 + networkSecurityConfig
│   └── res/xml/network_security_config.xml  # opac.nlc.cn 明文白名单
├── pubspec.yaml
└── docs/                                    # 已有
```

每个子目录维护自己的 `.gitignore`（per global Constitution），`flutter create` 会自动生成。

## 3. 数据模型

```dart
// lib/db/tables.dart
class Books extends Table {
  IntColumn  get id          => integer().autoIncrement()();   // 代理 PK
  TextColumn get isbn        => text().unique()();             // 业务唯一键，UNIQUE 约束
  TextColumn get title       => text()();
  TextColumn get author      => text().nullable()();
  TextColumn get publisher   => text().nullable()();
  TextColumn get pubDate     => text().nullable()();
  TextColumn get description => text().nullable()();
  TextColumn get coverUrl    => text().nullable()();   // 豆瓣 CDN 大图 URL
  TextColumn get note        => text().nullable()();   // 用户备注
  IntColumn  get addedAt     => integer()();           // unix ms
  TextColumn get source      => text()();              // 'nlc' | 'manual'
}
```

drift codegen 会生成：
- `Book` 数据类（不可变，带 `copyWith`，含 `id` 字段）
- `BooksCompanion`（用于 INSERT，`id` 未 set 时由 SQLite 自动分配）
- 表的 `CREATE TABLE` SQL：
  ```sql
  CREATE TABLE books (
    id          INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    isbn        TEXT    NOT NULL UNIQUE,
    title       TEXT    NOT NULL,
    ...
  );
  ```

**关键决策**：
- 主键用自增 INT（drift 标准约定，也是 Rails / Django / 大多数 ORM 默认）。
- ISBN 上加 `UNIQUE` 约束 → 重复 INSERT 由 SQLite 抛 `SqliteException(SQLITE_CONSTRAINT_UNIQUE)`，storage 层强制唯一不靠应用层 check-then-act。
- ISBN 必填且非空（手动录入也强制要求）。
- ISBN 存储前清洗：`isbn.replaceAll(RegExp(r'[\s-]'), '').toUpperCase()`，统一去掉空格/连字符并把 ISBN-10 末位 `x` 转大写，避免 `"978-7-..."` 与 `"9787..."` 不匹配。
- `BookSource` 用 `text` 列存字符串 `'nlc' | 'manual'`，repository 层做枚举↔字符串转换；不引 drift enum 列以减少 codegen 复杂度。
- `addedAt` 存 unix ms（int），便于 `ORDER BY` 和跨时区。
- `delete` 操作 by `id`，不 by `isbn`（PK 删更直接，且 Book 对象总是带 id）。

## 4. 关键模块设计

### NlcService

```dart
class NlcService {
  final Dio _dio;
  Future<NlcBookData?> fetchByIsbn(String isbn);
}

class NlcBookData {
  final String isbn;
  final String title;
  final String? author;
  final String? publisher;
  final String? pubDate;
  final String? description;
}
```

**实现要点**：
1. `GET http://opac.nlc.cn/F` → 从响应 HTML regex 提取动态 session URL
2. `GET {SEARCH_URL_TEMPLATE.format(isbn=isbn)}` 拿到结果 HTML
3. 用 `html` 包解析 `<table id="td">`，逐行抽取 `<td class="td1">` 键值对
4. 复刻原 Python 插件的字段映射逻辑（题名与责任 → title, 著者 → author, 出版项 → publisher/pubDate, 内容提要 → description）
5. 找不到 table → 返回 null

**不做的**：限速（PROMPT 决议）、并发抓取、模糊搜索（仅 ISBN 精确查）。

### DoubanCoverService

```dart
class DoubanCoverService {
  final Dio _dio;
  Future<String?> fetchCoverUrl(String isbn);
}
```

**实现要点**：
1. `GET https://book.douban.com/isbn/{isbn}/`（dio 自动跟 302）
2. 用 regex `s\d+\.jpg` 在响应 HTML 里抓第一个匹配
3. 拼接 `https://img1.doubanio.com/view/subject/l/public/{matched}` 返回
4. 任何异常或无匹配 → 返回 null（不阻塞主流程）

### BookRepository

```dart
class BookRepository {
  final AppDatabase _db;
  BookRepository(this._db);

  Future<List<Book>> getAll();              // SELECT ... ORDER BY added_at DESC
  Stream<List<Book>> watchAll();            // drift 内置 .watch()
  Future<Book?> findByIsbn(String isbn);    // SELECT WHERE isbn = ?
  Future<Book?> findById(int id);

  /// 新增；返回自增主键 id
  /// 重复 ISBN 抛 [DuplicateIsbnException]（由 SQLite UNIQUE 触发，非应用层判断）
  Future<int> save(BooksCompanion book) async {
    try {
      return await _db.into(_db.books).insert(book);
    } on SqliteException catch (e) {
      if (e.extendedResultCode == 2067) {  // SQLITE_CONSTRAINT_UNIQUE
        throw DuplicateIsbnException(book.isbn.value);
      }
      rethrow;
    }
  }

  Future<void> delete(int id);
}

class DuplicateIsbnException implements Exception {
  final String isbn;
  DuplicateIsbnException(this.isbn);
}
```

### IsbnLookupNotifier (Riverpod AsyncNotifier)

```dart
sealed class IsbnLookupResult {
  const IsbnLookupResult();
}
class AlreadyExists extends IsbnLookupResult { final Book book; }
class Fetched extends IsbnLookupResult { final NlcBookData data; final String? coverUrl; }
class NotFoundOrFailed extends IsbnLookupResult { final String reason; }

class IsbnLookupNotifier extends AsyncNotifier<IsbnLookupResult?> {
  Future<void> lookup(String isbn);  // 同 ISBN 防抖在外层（ScanPage）做
}
```

**lookup 内部流程**：
1. `state = AsyncLoading()`
2. `repo.findByIsbn(isbn)` → 命中即 `AlreadyExists`，return
3. 并行 `Future.wait([nlcService.fetchByIsbn, doubanCoverService.fetchCoverUrl])`
4. NLC 命中 → `Fetched(data, coverUrl)`
5. NLC miss → `NotFoundOrFailed(reason)`

## 5. 关键流程

### 扫码流程

```
ScanPage（mobile_scanner 持续扫描）
  │
  ├─ 检测到 ISBN
  │
  ├─ debounce 检查：与上次相同 ISBN 间隔 < 2s 则忽略
  │
  ├─ pause scanner（避免连环触发）
  │
  └─ IsbnLookupNotifier.lookup(isbn)
       │
       ├─ AlreadyExists → push BookDetailPage(book)，返回时 resume scanner
       │
       ├─ Fetched → showModalBottomSheet(ConfirmBookSheet)
       │     ├─ 用户点"保存" → repo.save() → 关闭 sheet → toast "已加入" → resume scanner
       │     ├─ 用户点"手动编辑" → push ManualEntryPage(prefilled NLC 数据)
       │     └─ 用户点"取消" → 关闭 sheet → resume scanner
       │
       └─ NotFoundOrFailed → 弹"没找到，手动录入?" 对话框
             ├─ 是 → push ManualEntryPage(prefilled isbn only)
             └─ 否 → resume scanner
```

### 手动录入流程

```
ManualEntryPage
  │
  ├─ 表单：title (必填) / isbn / author / publisher / pubDate / note
  │
  ├─ 提交校验：
  │     ├─ title 空 → 内联错误
  │     └─ isbn 非空且 repo.findByIsbn(isbn) 命中 → 错误"这本书已在图书馆"
  │
  └─ repo.save(Book(source: manual, addedAt: now)) → pop → toast
```

### 详情删除流程

```
BookDetailPage
  │
  └─ 点"删除"按钮 → showDialog 二次确认 → repo.delete(id) → pop
```

## 6. TDD 关键测试用例

### NlcService（用 fixtures，不打真实网络）

```
✓ fetchByIsbn 解析正常响应 → 返回完整字段（书名/作者/出版社/出版年/简介）
✓ fetchByIsbn HTML 中无 table#td → 返回 null
✓ fetchByIsbn 字段缺失（如无内容提要）→ 对应字段为 null，其他字段正常
✓ fetchByIsbn dio 超时 → 抛出可识别异常（让上层降级）
```

### DoubanCoverService

```
✓ fetchCoverUrl 从 sample HTML 提取 cover ID 并拼成完整 URL
✓ fetchCoverUrl HTML 中无 s\d+\.jpg 模式 → 返回 null
✓ fetchCoverUrl 网络异常 → 返回 null（不抛）
```

### BookRepository（用 drift 的 NativeDatabase.memory()）

```
✓ save 新 ISBN → 返回自增 id；后续 findById / findByIsbn 都能取回
✓ save 重复 ISBN → 抛 DuplicateIsbnException（由 SQLite UNIQUE 触发，非应用层 check）
✓ findByIsbn 不存在 → null
✓ getAll 按 addedAt 倒序
✓ delete(id) 后 findById → null
✓ watchAll 在 save/delete 时推新事件
✓ ISBN 输入含空格/连字符 → repository 内部清洗后一致存储
```

### IsbnLookupNotifier（mock NlcService、DoubanCoverService、BookRepository）

```
✓ lookup 时 repo 命中 → state = AlreadyExists(book)，未调用 NLC/Douban
✓ lookup NLC 命中 + 豆瓣命中 → state = Fetched(data, coverUrl)
✓ lookup NLC 命中 + 豆瓣失败 → state = Fetched(data, null)
✓ lookup NLC 返回 null → state = NotFoundOrFailed
✓ lookup NLC 异常 → state = NotFoundOrFailed
```

### 不做单元测试的部分

- ScanPage（依赖摄像头硬件，靠真机手动验收）
- 路由跳转（靠真机验收）
- 实际网络请求（靠真机验收 + 抓 fixture）

## 7. Android 平台配置

### `android/app/src/main/AndroidManifest.xml`

```xml
<uses-permission android:name="android.permission.INTERNET"/>
<uses-permission android:name="android.permission.CAMERA"/>

<application
    android:networkSecurityConfig="@xml/network_security_config"
    ...>
```

### `android/app/src/main/res/xml/network_security_config.xml`

```xml
<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="false"/>
    <domain-config cleartextTrafficPermitted="true">
        <domain includeSubdomains="true">opac.nlc.cn</domain>
    </domain-config>
</network-security-config>
```

只为 NLC 域名开明文，其他域名一律 HTTPS。

## 8. 任务拆解（执行顺序）

### Phase 1 — Bootstrap

1. `flutter create .`（在 repo 根，会保留 docs/ 等已有文件）
2. 编辑 `pubspec.yaml`：
   - dependencies：`dio` `html` `drift` `sqlite3_flutter_libs` `path_provider` `mobile_scanner` `cached_network_image` `flutter_riverpod`
   - dev_dependencies：`drift_dev` `build_runner` `mockito` `build_test`
3. `flutter pub get`
4. 改 Android 配置：`AndroidManifest.xml`（权限）+ `network_security_config.xml`（明文白名单）+ `build.gradle`（minSdk 21）
5. `flutter run` 验空白工程能跑到真机或模拟器

### Phase 2 — DB schema + Repository（TDD）

6. 写 `lib/db/tables.dart`（`Books` 表，含 `id` 自增 PK、`isbn` UNIQUE）+ `lib/db/app_database.dart`（`@DriftDatabase` 类）
7. `dart run build_runner build --delete-conflicting-outputs` 生成 `app_database.g.dart`
8. 先写 `test/services/book_repository_test.dart`（红，用 `NativeDatabase.memory()`），覆盖 7 条测试用例
9. 实现 `lib/services/book_repository.dart`（绿）
10. 跑通所有 repository 测试，重点确认 UNIQUE 重复 INSERT 抛 `DuplicateIsbnException`

### Phase 3 — Services（TDD）

11. 真机或 curl 抓两份 NLC 真实响应（命中 + 未命中），存 `test/fixtures/`
12. 写 `nlc_service_test.dart`（红）
13. 实现 `nlc_service.dart`（绿）
14. 抓豆瓣 sample 存 fixture，同步骤做 `douban_cover_service`

### Phase 4 — Providers（TDD）

15. 写 `isbn_lookup_provider_test.dart`（mock 三个依赖，红）
16. 实现 `providers/`（绿）

### Phase 5 — UI（按页面顺序）

17. `main.dart`：构造 AppDatabase（path_provider 拿 db 路径）+ ProviderScope（注入 db & repository）+ MaterialApp + HomePage
18. `home_page.dart`：BottomNavigationBar 切换 Scan / List
19. `list_page.dart`：StreamProvider 渲染 + 空态 + 跳详情
20. `book_detail_page.dart`：只读字段 + 删除二次确认
21. `manual_entry_page.dart`：表单 + 校验 + 保存
22. `scan_page.dart`：mobile_scanner + 防抖 + 调 lookup → 分支跳转
23. `confirm_book_sheet.dart`：底部弹层确认
24. `book_cover.dart` + `book_card.dart`：cached_network_image + Referer header

### Phase 6 — 真机验收

25. `flutter run`，按 PROMPT 第 7 节 7 条验收标准逐条走一遍
26. 修发现的 bug
27. 写 `docs/1-Flutter迁移与NLC接入/SUMMARY.md`

## 9. 风险与应对

| 风险 | 应对 |
|---|---|
| NLC 动态 URL 机制变化导致首次拉取失败 | 在 NlcService 加 fallback：跳过动态 URL 直接打固定 search URL，看是否仍可用（python 插件加这一步可能是历史问题） |
| 豆瓣 CDN 封 IP（短期） | 不阻塞主流程，封面 null 显示占位图 |
| mobile_scanner 在某些机型上权限/相机初始化崩溃 | 真机验收时遇到再具体处理；准备好 fallback 是手动录入 |
| drift codegen 较慢，每次改 schema 都要重跑 | 开发期用 `dart run build_runner watch` 后台监听 |
| SQLite UNIQUE 异常码在不同平台/版本可能差异 | 同时检查 `e.extendedResultCode == 2067` 和 `e.message.contains('UNIQUE')`，双保险 |
| Android 12+ 摄像头权限新弹窗不出现 | 用 `permission_handler` 包做兜底（pubspec 不预装，按需加） |

## 10. 完成定义（DoD）

- 所有单测绿
- PROMPT 第 7 节 7 条验收标准全过
- `flutter analyze` 零警告
- `flutter doctor` 无致命错误
- 提交 SUMMARY.md
