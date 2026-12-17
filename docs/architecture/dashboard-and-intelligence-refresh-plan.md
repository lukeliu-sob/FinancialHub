# FinancialHub Dashboard 重构与情报采集打通设计文档

> 状态：**Implemented（已按审查方案实施并通过离线门禁与前端构建）**  
> 日期：2026-12-17  
> 关联既有需求：`REQ-FH-004`、`REQ-FH-006`、`REQ-FH-009`、`REQ-FH-010`（均已 `implemented`，本次改动严格保持向后兼容，不修改已批准的 `statement` 与 `fit_criterion`）  
> 新增需求（2026-12-17 由项目负责人批准）：`REQ-FH-015`（Worker 每轮按关注列表采集）、`REQ-FH-016`（情报列表筛选与 `POST /api/v1/intelligence/refresh`）、`REQ-FH-018`（GET 不触发采集；刷新端点按客户端限流）

---

## 1. 背景与当前问题诊断

实测本地数据库（`data/financialhub.db`）已采集 61 条情报（`fed_press_rss` 20 条、`sina_7x24` 20 条、`eodhd_news` 20 条、`hacker_news` 1 条），但前端界面完全看不到新闻。根因如下：

1. **采集端未按标的拉取个股新闻**：`backend/worker/scheduler.py` 仅调用无参 `pipeline.run_once()`，采集的均为全市场/宏观流（`related_symbols` 为空或其他随机标的），预设标的 `AAPL.US`、`0700.HK`、`600519.SHG` 在库中的匹配新闻数均为 `0`。
2. **前端未接入全市场情报接口**：`GET /api/v1/market/{symbol}` 严格按 `related_symbols` 过滤个股新闻；前端 `App.vue` 从未调用 `GET /api/v1/intelligence`，导致已入库的 61 条宏观/媒体/社媒新闻全部不可见。
3. **API 层缺少按需采集与手动刷新能力**：`create_app()` 中 `app.state.pipeline` 默认为 `None`，既没有在查询个股时按需拉取新闻，也没有提供手动触发采集的端点。
4. **前端信息架构单一**：当前为单页顶栏布局，Token 输入、标的搜索、视图切换混在顶部，缺乏独立的「新闻汇总」与「我的关注」视图。

---

## 2. 后端改进设计（打通情报采集与刷新链路）

### 2.1 抽取公共采集器工厂
- 新建共享构建函数（例如在 `backend/providers/news/factory.py` 或 `backend/providers/news/pipeline.py` 中提供 `build_default_pipeline(db, settings)`），由 `backend/worker/scheduler.py` 和 `backend/api/app.py` 共同复用，避免重复配置。
- 默认挂载 Wave 1 采集器：
  - `T1_OFFICIAL`：`fed_press_rss`（Federal Reserve RSS）
  - `T2_MEDIA`：`cnbc_markets_rss`、`sina_7x24`，以及配置了 `EODHD_API_KEY` 时的 `eodhd_news`
  - `T3_SOCIAL`：`hacker_news`，以及配置了 `ZHIHU_ACCESS_SECRET`（与 CLI 路径）时的 `zhihu_open`

### 2.2 新增手动/按需刷新端点：`POST /api/v1/intelligence/refresh`
- **请求体（可选 JSON）**：
  ```json
  {
    "symbol": "AAPL.US",
    "limit_per_source": 20
  }
  ```
  - `symbol` 为 `null` / 省略时：运行全市场/宏观情报采集（`pipeline.run_once(query=None, limit_per_source=...)`）。
  - `symbol` 非空时：先通过 `CanonicalSymbol.normalize(symbol)` 校验，再以 `query=canonical` 调用支持按标的/关键词查询的采集器（并在单源失败隔离下持久化）。
- **响应体**：
  ```json
  {
    "status": "ok",
    "symbol": "AAPL.US",
    "items_persisted": 5,
    "duplicates_skipped": 12,
    "reports": [
      {
        "source_id": "eodhd_news",
        "status": "ok",
        "fetched_count": 17,
        "persisted_count": 5,
        "error": null
      }
    ],
    "data_timestamp_utc": "2026-12-17T08:30:00Z"
  }
  ```
- **安全与不变量约束**：
  - 受 `AuthAndRateLimitMiddleware`（`REQ-FH-007`）保护，云端启用鉴权时必须携带 Bearer Token，并受滑窗限流保护，防止被刷接口。
  - 所有异常信息经过敏感参数脱敏（`REQ-FH-012`），绝不泄露 `api_token` / `secret`。
  - 采集器单源失败严格隔离，不影响其他来源（`REQ-FH-006`）。

### 2.3 个股查询与定时调度补齐
- **`GET /api/v1/market/{symbol}`**：
  - ~~支持可选查询参数 `refresh_news`~~ —— **已移除（REQ-FH-018）**：GET 路由不得触发情报采集。个股新闻改为前端「抓取该股新闻」按钮调用 `POST /api/v1/intelligence/refresh`（传入 `symbol`）后重新加载视图；该端点按客户端限流 6 次 / 60 秒，与 `AUTH_ENABLED` 无关。
  - ~~同步确保 `EODHDNewsCollector` 在按 `query=AAPL.US` 采集时，将查询标的补入 `related_symbols`~~ —— **未实施**：该改动会把查询标的写入与其无关的宏观条目，违反 `tests/offline/unit/test_wave1_intelligence_collectors.py` 中的既有断言，已回退。现行为：`related_symbols` 仅来自上游返回的 `symbols` 字段，并在规范化后去重。
- **`GET /api/v1/intelligence`**：
  - 保留现有参数 `symbol`、`tier`、`limit`，新增可选 `source_id` 过滤参数，并在响应中附加 `tier_counts`（`T1_OFFICIAL` / `T2_MEDIA` / `T3_SOCIAL` 统计）和 `available_sources`，便于前端筛选条展示数量。
- **`backend/worker/scheduler.py`**：
  - 每轮 `run_once()` 除执行全市场 `pipeline.run_once()` 外，对 `watchlist` 中每个标的再执行一轮按标的采集（隔离错误、不中断主循环）。

---

## 3. 前端改进设计（深色金融终端风 Dashboard）

### 3.1 视觉风格：深色金融终端风
- **色彩体系**（延续并深化 `frontend/src/style.css` 的深色主题）：
  - 主背景：`#090e1a`（深邃午夜蓝黑）
  - 侧边栏与卡片表层：`#111827` / `#162033`
  - 细边框分割：`#243249`
  - 主文字：`#f1f5f9`，次级信息：`#94a3b8`
  - 强调色：`#38bdf8`（冰蓝高亮当前菜单与聚焦态）
  - 语义涨跌与状态色：健康/上涨 `#10b981`，警示/观察 `#f59e0b`，风险/下跌 `#ef4444`
  - 数字与价格统一使用 `font-variant-numeric: tabular-nums`，保证对齐清晰。

### 3.2 整体框架（Sidebar + Topbar + Workspace + Footer）
```text
+-----------------------+------------------------------------------------------+
| FinancialHub          | [当前视图标题]      [快捷搜索 AAPL.US] [Beginner/Pro]  |
|-----------------------+------------------------------------------------------+
| 导航                   |                                                      |
|  ● 金融产品查询         |                   主工作区 (Active View)             |
|  ○ 新闻汇总     [61]   |                                                      |
|  ○ 我的关注     [3]    |                                                      |
|                       |                                                      |
|-----------------------|                                                      |
| 系统状态               |                                                      |
|  ● API 在线            |                                                      |
|  ○ LLM 关闭 (安全回退) |------------------------------------------------------+
|  [连接与 Token 设置]   | 免责声明 + Data UTC 时间戳 (REQ-FH-004 固定展示)      |
+-----------------------+------------------------------------------------------+
```
- **不做「量化导出」侧边栏菜单**，同时移除 `ProDashboard.vue` 中面向前端用户的量化导出按钮（后端 `/api/v1/quant/export` 接口与 `REQ-FH-001` 仍完整保留供量化脚本/API 调用）。
- **响应式**：桌面端侧边栏固定宽 `240px`；窄屏（`< 900px`）自动收起为顶部抽屉菜单。

### 3.3 三个核心侧边栏页面

#### 页面 1：金融产品查询（默认首页）
- **顶部操作**：搜索任意 `CanonicalSymbol`（如 `AAPL.US`、`0700.HK`、`600519.SHG`），快速切换预设或自选标的，提供 **「★ 加入关注 / 已关注」** 切换按钮。
- **双视图模式（遵循 `REQ-FH-010`）**：
  - 默认 **`Beginner View`**：通俗摘要、4 张金融健康卡片（`healthy / watch / caution / neutral`）、Guarded AI Narrative（含 Fail-Closed 确定性事实回退展示）。
  - 一键切换 **`Pro View`**：SMA-20 / RSI-14 / 年化波动率卡片、Adjusted Close SVG 走势图、最近 OHLCV 明细表（不含前端导出按钮）。
- **个股相关新闻面板**：
  - 展示与当前标的关联的新闻卡片（带 `T1 / T2 / T3` 徽章）。
  - 面板右上角提供 **「抓取该股新闻」** 按钮：点击调用 `POST /api/v1/intelligence/refresh`（传入当前 `symbol`）并自动重载当前视图；若仍无个股专属新闻，给出「前往新闻汇总查看全市场宏观情报」快捷跳转链接。

#### 页面 2：新闻汇总（Intelligence Hub）
- **筛选与控制栏**：
  - **可信度分层 Tab**：`全部` / `T1 官方` / `T2 权威媒体` / `T3 社交观点`（附带数量徽标）。
  - **来源下拉/标签筛选**：按 `fed_press_rss`、`sina_7x24`、`eodhd_news`、`hacker_news`、`zhihu_open` 筛选。
  - **关键词过滤框**：对已加载新闻的标题、摘要、标的代码进行即时筛选。
  - **「立即采集刷新」按钮**：触发 `POST /api/v1/intelligence/refresh` 全市场采集，完成后显示提示条（例如：`本次新增 X 条，跳过重复 Y 条`）并刷新列表。
- **新闻卡片流**：
  - 每条显示：`CredibilityBadge`（T1/T2/T3）、来源 ID、UTC 发布时间、标题（经 `safeHref` 校验的 `http/https` 安全外链）、正文摘要。
  - 若存在 `related_symbols`，渲染为可点击的标的 Chip，**点击后自动切换到「金融产品查询」并加载该标的**。

#### 页面 3：我的关注（Watchlist）
- **自选管理**：
  - 使用 `localStorage`（key: `fh_watchlist_v1`）持久化，首次打开默认预置 `["AAPL.US", "0700.HK", "600519.SHG"]`。
  - 支持顶部输入框添加新 `CanonicalSymbol`，支持单条移除。
- **自选看板**：
  - 以卡片网格展示每只关注标的的最新价格、涨跌幅、整体健康状态标签、关联新闻条数与简要摘要。
  - 点击任意卡片直接跳转到「金融产品查询」查看完整详情。
  - 提供 **「刷新全部自选」** 按钮（串行/限并发拉取自选行情与最新新闻，避免触发后端限流）。

#### 侧边栏底部：系统状态 & Token 设置
- 页面挂载时请求 `GET /api/v1/health`，显示：
  - API 连接状态（在线 / 离线）
  - LLM 模式（已启用 / 已关闭 Fail-Closed）
  - 鉴权状态（本地免鉴权 / 云端 Bearer 鉴权）
- 点击「连接与 Token 设置」展开输入 `Cloud API Token`（仍存 `sessionStorage`，不写入 `localStorage`）；当任一请求返回 `401` 时自动展开并高亮提示。

---

## 4. 代码改动文件清单

### 后端
- `backend/providers/news/pipeline.py`：新增 `build_default_pipeline(db, settings)` 公共工厂函数。
- `backend/worker/scheduler.py`：复用 `build_default_pipeline`，并在 `run_once()` 中增加按 `watchlist` 拉取个股新闻的隔离循环。
- `backend/api/app.py`：
  - `create_app()` 默认挂载 `build_default_pipeline`。
  - 新增 `POST /api/v1/intelligence/refresh`。
  - 增强 `GET /api/v1/intelligence`（支持 `source_id` 过滤及 `tier_counts` / `available_sources` 返回）。
- `backend/providers/news/collectors.py`：核对 `EODHDNewsCollector` 按 `query` 抓取时的 `related_symbols` 归属逻辑。

### 前端
- `frontend/src/types/api.ts`：补充 `HealthResponse`、`IntelligenceListResponse`、`IntelligenceRefreshResponse`、`NavSection` 类型。
- `frontend/src/services/apiClient.ts`：新增 `fetchHealth()`、`fetchIntelligence()`、`refreshIntelligence()`（移除未使用的 `downloadQuantExport` 或保留工具函数不暴露 UI）。
- `frontend/src/components/SidebarNav.vue`（新建）：深色侧边栏导航 + 系统状态 + 折叠式 Token 设置。
- `frontend/src/components/NewsHubView.vue`（新建）：新闻汇总页（T1/T2/T3 分层、来源筛选、关键词搜索、一键采集刷新、标的跳转）。
- `frontend/src/components/WatchlistView.vue`（新建）：我的关注页（自选增删、概览卡片、跳转详情）。
- `frontend/src/components/BeginnerDashboard.vue` & `ProDashboard.vue`：适配深色终端样式，新增「★ 加入/取消关注」与「抓取该股新闻」按钮，移除 `ProDashboard` 的前端量化导出按钮。
- `frontend/src/App.vue` & `frontend/src/style.css`：重构为深色 Dashboard 壳层布局与统一样式变量。

### 测试
- `tests/offline/unit/test_intelligence_api.py`（新建）：离线测试 `GET /api/v1/intelligence` 过滤与统计、`POST /api/v1/intelligence/refresh`（全市场与单标的、失败隔离、错误脱敏、鉴权保护）。
- `tests/offline/unit/test_worker_scheduler.py`：补充 watchlist 个股新闻采集与错误隔离用例。

---

## 5. 不变量与门禁影响评估

| 规则 / 需求 | 影响评估 |
|---|---|
| `REQ-FH-001`（As-Of 零前视偏差） | 后端 `/api/v1/quant/export` 完整保留，不受前端移除导出按钮影响。 |
| `REQ-FH-002` / `REQ-FH-003`（LLM 安全与注入防护） | 无变更，继续沿用 `LLMGateway` 与 `UntrustedTextEnvelope`。 |
| `REQ-FH-004`（免责声明与 UTC 时间戳） | 全局底部栏与分析接口继续强制展示后端返回的免责声明与 UTC 时间戳。 |
| `REQ-FH-007`（鉴权与限流） | 新增 `POST /api/v1/intelligence/refresh` 自动经过同一中间件，受 401/429 保护。 |
| `REQ-FH-010`（默认 Beginner View + Pro 切换 + T1/T2/T3） | 完整保留并强化（新闻汇总页同样强制展示 `T1/T2/T3` 徽章）。 |
| `REQ-FH-011..013`（Spec 门禁、密钥扫描、防空壳测试） | 新测试均包含实质性断言，实施后需运行 `python scripts/gate.py` 与 `npm --prefix frontend run build` 验证。 |

---

## 6. 验证计划（代码实施后执行）
1. `python scripts/gate.py`：确认 spec、密钥扫描、防空壳 AST 检查与全部离线 pytest 通过。
2. `npm --prefix frontend run build`：确认 Vue 3 + TypeScript 类型检查与 Vite 生产构建零报错。
3. 本地实测验证：启动 FastAPI + Vite，在深色 Dashboard 中验证「新闻汇总」直接展示本地已采集的 61 条新闻、点击「立即采集刷新」生效、以及「金融产品查询」和「我的关注」交互闭环。
