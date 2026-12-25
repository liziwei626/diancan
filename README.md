# 🍳 菜谱小站 Recipe Hub

从 **下厨房 / 豆果美食 / 香哈** 采集文字菜谱与图片，建成可检索的菜谱库；提供菜谱浏览、按食材反查、购物车、点餐下单、管理员接单、自由搭配。

**全部运行在 GitHub 上**：没有服务器、没有数据库、没有任何外部部署。

- 站点：`https://liziwei626.github.io/diancan/`（GitHub Pages）
- 存储：GitHub 仓库文件（`data/`）
- 写入：GitHub Issues → Actions（`scripts/gh_backend.py`）→ `data/store/*.json`
- 采集 / 补全 / 通知：GitHub Actions 定时任务

---

## 一、架构

| 组件 | 位置 | 说明 |
| :--- | :--- | :--- |
| 前端 | GitHub Pages | 原生 HTML/CSS/JS，静态托管（`static/` → `site/`） |
| 读数据 | `data/index/*` + `data/details.json` + `data/store/db.json` | 浏览器直读，零令牌 |
| 写数据 | GitHub Issues | 网页生成预填好的 Issue，用户点 Create 提交 |
| 业务后端 | Actions + `scripts/gh_backend.py` | 监听 `issues: [opened]`，执行指令并回评论、关 Issue |
| 菜谱采集 | Actions + `scripts/scrape_recipes.py` / `build_index.py` | 每日 / 按需抓取，提交回仓库 |
| 自动补全 | Actions + `scripts/enrich.py --auto` | 每 15 分钟补 250 条标题/封面/食材/步骤 |
| 订单通知 | Actions + `scripts/notify_new_orders.py` | 每 10 分钟推送 QQ / 企业微信 |

```
static/*.html                 页面
static/js/github-store.js     浏览器端存储层（拦截 /api/*，读静态文件 + 生成 Issue）
static/js/app.js              UI 公共逻辑
scripts/build_static_site.py  Pages 构建（分片、同名合并、路径改写、db.json 聚合）
scripts/gh_backend.py         Issue 后端（注册/下单/确认/搭配/补全）
scripts/scrape_recipes.py     采集
scripts/enrich.py             详情补全（recipe-scrapers 兜底 + BeautifulSoup）
scripts/fill_titles.py        标题/封面批量补全
scripts/notify_new_orders.py  订单通知
scripts/make_user.py          本地生成用户文件（PBKDF2）
data/index.json               20 万条轻量索引 {id,title,category,source,source_url,img}
data/details.json             详情表 {id: {ingredients, steps, description}}
data/titles.json              后台补全的标题/封面/分类
data/store/users/*.json       用户
data/store/orders/*.json      订单
data/store/combos/*.json      搭配
data/store/db.json            上面三者的聚合（网页一次读取）
data/queue/*.json             按需补全队列
```

---

## 二、全部都在 GitHub 上（核心机制）

### 读（匿名、零令牌）

站点是纯静态的，`data/index/manifest.json` + `data/index/shard-00X.json`（每片 5000 条）、
`data/details.json`、`data/variants.json`、`data/store/db.json` 全部从仓库直接提供。
首屏只拉第一片索引，筛选 / 搜索时才加载全量分片。

### 写（零令牌，用 GitHub 账号）

网页不持有任何 PAT。任何写操作都会生成一个**预填好的 GitHub Issue 链接**，
用户点按钮打开 → 点绿色 **Create** → Actions 处理 → 在 Issue 里回结果并关闭：

| 操作 | Issue 标题 | 写入位置 |
| :--- | :--- | :--- |
| 注册 | `[注册] 用户名` | `data/store/users/<用户名>.json`（salt + PBKDF2-SHA256，150000 次） |
| 下单 | `[下单] 用户名` | `data/store/orders/<时间戳>.json` |
| 确认 / 取消订单 | `[确认订单] ID` / `[取消订单] ID` | 对应订单 `status`（只认管理员 GitHub 账号） |
| 保存搭配 | `[保存搭配] 用户名` | `data/store/combos/<ID>.json` |
| 补全详情 | `[补全] 菜谱ID` | `data/queue/<ID>.json` |

安全约束：
- 注册时密码在浏览器本地做 PBKDF2，Issue body 里只有 `salt` / `hash`，**明文密码不离开浏览器**。
- 注册会记录 Issue 作者的 GitHub 账号（`github_login`），后续下单 / 保存搭配只接受同一个 GitHub 账号提交的 Issue。
- 确认 / 取消订单只接受 `ADMIN_USERNAME`（默认 `liziwei626`）提交的 Issue。
- 登录在浏览器本地读 `db.json` 的 hash 校验，不经过任何服务器。

### 预置管理员

`data/store/users/liziwei626.json`（角色 admin）。改密码：

```bash
python scripts/make_user.py --username liziwei626 --password 新密码 --role admin
```

> 网页登录时 `db.json` 读取自 `raw.githubusercontent.com`（绕开 Pages 构建延迟），Actions 写入后约 1~5 分钟可见。

---

## 三、页面

| 路径 | 说明 |
| :--- | :--- |
| `/` | 菜谱浏览、关键词搜索、按食材反查、分类胶囊、待补全筛选 |
| `/recipe?id=` | 菜谱详情；同名多做法用 `做法1 / 做法2 / …` 标签页 |
| `/login` `/register` | 登录（本地校验）/ 注册（生成 `[注册]` Issue） |
| `/cart` | 购物车（localStorage）；结算生成 `[下单]` Issue |
| `/orders` | 我的订单与状态（读 `db.json`） |
| `/admin/orders` | 管理员接单；确认/取消生成对应 Issue |
| `/combo` | 自由搭配：跨分类勾选 → 合并食材清单 → 加购 / 保存搭配 |

---

## 四、数据管道

### 1. 采集（`scripts/scrape_recipes.py` / `scripts/build_index.py`）
- 香哈 sitemap 47 个分片，每片 1 万 URL，20 次请求拿到 20 万条索引
- 下厨房 / 豆果有风控，走 `data/curated_recipes.json` + `scripts/import_curated.py`
- `scrape.yml` 每日 03:00 UTC 运行，可 `workflow_dispatch` 指定来源/页数/条数

### 2. 按需补全（`scripts/enrich.py`）
- 队列 `data/queue/*.json`（详情页点「抓取完整做法」→ `[补全]` Issue 写入）
- 解析优先 `recipe-scrapers`（离线 `scrape_html(html, online=False)`），失败回退 BeautifulSoup
- 写入 `data/details.json` + `data/titles.json`，同时回填封面
- `--auto` 模式：`auto_enrich.yml` 每 15 分钟 250 条（游标 `data/details_state.json`）
- `--reparse`：离线重解析已有 HTML，不发请求

### 3. 标题批量补全（`scripts/fill_titles.py`）
- 香哈最新菜谱分页，1 次请求 24 条标题/封面/分类
- 只写 `data/titles.json` 与 `data/index/backfill_state.json`，构建时合并
- `backfill_titles.yml` 每 4 小时 1500 页（并发 4）

### 4. 同名菜合并（`做法1 / 做法2 / …`）
- 构建时按归一化菜名（去括号、去空格、去「的做法 / 家常版 / 正宗」等后缀）分组
- 同名合并为一张卡片标注「N 种做法」，详情页标签页切换
- 产物：`data/variants.json`；索引条目带 `g`（组 ID）与 `n`（做法数）

### 5. 订单通知（`scripts/notify_new_orders.py`）
- `notify.yml` 每 10 分钟扫 `data/store/orders/*.json` 中 `status=pending` 且 `notified_at` 为空
- 按 `NOTIFY_CHANNEL=qq|wecom` 推送；成功后回写 `notified_at` 并重建 `db.json`
- 幂等：`notified_at` 去重
- 本地预览：`python scripts/notify_new_orders.py --dry-run`
- 手动标记：`python scripts/notify_new_orders.py --mark-notified`

---

## 五、GitHub Actions 清单

| Workflow | 触发 | 作用 |
| :--- | :--- | :--- |
| `ci.yml` | push / PR | `pytest -q` |
| `pages.yml` | push main / 每 6 小时 / 手动 | 构建并发布 Pages |
| `issue_backend.yml` | `issues: [opened]` | 执行 Issue 指令、回评论、关 Issue、提交 `data/store` |
| `scrape.yml` | 每日 03:00 UTC / 手动 | 采集菜谱与图片 |
| `auto_enrich.yml` | 每 15 分钟 / 手动 | 自动补全 250 条详情 |
| `enrich.yml` | 每 15 分钟 / `data/queue/**` 变更 / 手动 | 处理按需补全队列 |
| `backfill_titles.yml` | 每 4 小时 / 手动 | 批量补标题/封面/分类 |
| `notify.yml` | 每 10 分钟 / 手动 | 新订单推送 QQ / 企业微信 |

### Secrets 清单

| Secret | 用途 |
| :--- | :--- |
| `ADMIN_USERNAME` | 管理员 GitHub 用户名（默认 `liziwei626`） |
| `NOTIFY_CHANNEL` | `qq` 或 `wecom` |
| `QQ_BOT_APPID` / `QQ_BOT_SECRET` / `QQ_GROUP_ID` | QQ 机器人 |
| `WECOM_CORP_ID` / `WECOM_AGENT_ID` / `WECOM_SECRET` / `WECOM_TO_USER` | 企业微信 |
| `XCF_COOKIE` / `DOUGUO_COOKIE` / `XIANGHA_COOKIE` | 采集遇到验证码时使用（可选） |
| `SCRAPE_PROXY` | 采集代理（可选） |

> QQ 群主动消息每月仅 4 条，只适合低频提醒；企业微信无此限制。

---

## 六、本地开发与测试

```bash
pip install -r requirements.txt
python scripts/build_static_site.py --out site      # 构建 Pages 站点
python -m http.server -d site 8000                  # 本地预览（相对路径可用）
pytest -q                                           # 测试脚本 + 构建产物
```

Issue 后端本地调试（不联网）：

```bash
python scripts/gh_backend.py --command "[注册] alice / a@b.com / 12345678"
python scripts/gh_backend.py --command "[登录] alice / 12345678"
python scripts/gh_backend.py --command "[下单] alice|1:2,3:1"
python scripts/gh_backend.py --command "[确认订单] <订单号>" --actor liziwei626
python scripts/gh_backend.py --command "[保存搭配] alice|周末餐|1,3,5"
python scripts/gh_backend.py --command "[补全] 12345"
python scripts/gh_backend.py --rebuild-db           # 重建 data/store/db.json
```

> 本地调试会在 `data/store/` 生成测试数据，提交前请删除或 `git checkout -- data/store`。

---

## 七、数据现状

- 索引：**200,000 条**（`data/index.json`，30MB；Pages 分 40 片，每片 5000 条）
- 有标题：186,494 条来自 `data/titles.json` 后台补全，合并后 17,078 条原始标题 → 12,895 道可浏览菜品
- 同名合并：分组存 `data/variants.json`（多做法组）
- 完整详情：8,000+ 条（`data/details.json`，随时间自动补全增长）
- 图片：9,000+ 张（`static/images/recipes/`）
