# 🍳 菜谱小站 Recipe Hub

从 **下厨房 / 豆果美食 / 香哈** 采集真实文字菜谱与图片，建成可检索的菜谱库；提供菜谱浏览、按食材反查、购物车、点餐下单、管理员接单。**纯前端站点部署在 GitHub Pages，用户与订单数据由 JS 通过 GitHub Contents API 直接写回仓库**，无需任何服务器。

- 站点：`https://liziwei626.github.io/diancan/`
- 数据后端：GitHub 仓库本身（`data/store/users/`、`data/store/orders/`）
- 采集：GitHub Actions 定时运行爬虫，把菜谱与图片提交回仓库

---

## 一、架构

| 组件 | 位置 | 说明 |
| :--- | :--- | :--- |
| 前端 | GitHub Pages | 原生 HTML/CSS/JS，静态托管 |
| 用户账号 / 订单 | **GitHub 仓库文件** | `static/js/github-store.js` 调 Contents API 读写 |
| 菜谱数据 | `data/recipes.json` + `static/images/recipes/` | 爬虫产出，Actions 自动提交 |
| 采集 / 通知 | GitHub Actions | 每日抓取 + 每 10 分钟订单通知 |
| 可选后端 | Render / Codespaces | `app/` 下保留完整 FastAPI 实现 |

```
static/index.html …           页面（构建时改写为相对路径）
static/js/github-store.js     GitHub 存储层（核心）
static/js/app.js              UI 公共逻辑
app/                          FastAPI 后端（可选，非 Pages 必需）
scripts/scrape_recipes.py     三站爬虫（JSON-LD 优先）
scripts/notify_new_orders.py  订单通知（QQ / 企业微信）
scripts/build_static_site.py  Pages 构建
scripts/make_user.py          生成用户（PBKDF2，与前端一致）
data/recipes.json             菜谱库
data/store/users/*.json       用户
data/store/orders/*.json      订单
```

---

## 二、数据怎么存到 GitHub（核心机制）

前端 `github-store.js` 拦截所有 `/api/*` 请求，用 **GitHub Contents API** 落到真实文件：

| 接口 | 落盘位置 | 说明 |
| :--- | :--- | :--- |
| `POST /api/auth/register` | `data/store/users/<用户名>.json` | 写入 `salt` + PBKDF2-SHA256 哈希（150000 次迭代） |
| `POST /api/auth/login` | 读取并校验 | 支持用户名或邮箱 |
| `POST /api/orders` | `data/store/orders/<时间戳>.json` | 订单含 items、status、notified_at |
| `GET /api/orders` | 列举 `orders/` 目录 | 过滤本人 |
| `PATCH /api/admin/orders/<id>/status` | 改写对应订单文件 | 确认 / 取消 |
| `GET /api/recipes` | 读 `data/recipes.json` | 无需令牌，匿名可浏览 |

购物车是临时态，存 `localStorage`；**下单时**才一次性写入 GitHub，避免每个加减都产生 commit。

### 配置写入令牌（一次性）

打开站点右上角 **🔑 存储设置**（`/setup`）：

1. 访问 [Fine-grained tokens](https://github.com/settings/tokens?type=beta) 新建令牌
2. Repository access → Only select repositories → 勾选 `liziwei626/diancan`
3. Permissions → Repository permissions → **Contents: Read and write**
4. 复制 `github_pat_...` 填进 setup 页，点“保存并验证”

令牌只存在你本机浏览器 `localStorage`，只用于本仓库，可随时在 GitHub 撤销。
> 注意：这是**个人令牌**，不适合分发给陌生访客。若要让任意访客下单，需改为后端模式（见第六节）。

### 预置管理员

| 用户名 | 密码 | 角色 |
| :--- | :--- | :--- |
| `liziwei626` | `diancan2026` | admin |

改密码：`python scripts/make_user.py --username liziwei626 --password 新密码 --role admin`

---

## 三、菜谱采集

`scripts/scrape_recipes.py` 抓取三站列表页 → 详情页 → 解析 → 下载图片 → 合并去重写 `data/recipes.json`。

解析优先级（抗改版）：
1. **JSON-LD `schema.org/Recipe`**（`recipeIngredient` / `recipeInstructions` / `image`）
2. **Microdata**（`itemprop=`）
3. **CSS 选择器兜底**（每站多套备选）

反爬应对：随机 UA、完整浏览器头、指数退避重试、请求抖动、可选 Cookie / 代理。

本地运行：

```bash
pip install requests beautifulsoup4 lxml
python scripts/scrape_recipes.py --source all --pages 3 --limit 40
python scripts/scrape_recipes.py --source xiachufang --pages 2 --limit 30
python scripts/scrape_recipes.py --merge-only      # 仅合并去重
```

遇到验证码时，从浏览器复制 Cookie 后：

```bash
export XCF_COOKIE="..."        # 或 DOUGUO_COOKIE / XIANGHA_COOKIE
export SCRAPE_PROXY="http://user:pass@host:port"   # 需要时
python scripts/scrape_recipes.py --source xiachufang
```

GitHub Actions 侧（`.github/workflows/scrape.yml`）：
- 每日 03:00 UTC 自动跑，也可手动 `workflow_dispatch` 指定来源/页数/条数
- 抓完自动 `git commit` 菜谱 JSON 与新图片
- 可配 Secrets：`XCF_COOKIE`、`DOUGUO_COOKIE`、`XIANGHA_COOKIE`、`SCRAPE_PROXY`

---

## 四、页面

| 路径 | 说明 |
| :--- | :--- |
| `/` | 菜谱浏览、关键词搜索、按食材反查 |
| `/recipe?id=` | 菜谱详情（食材、步骤、原站链接、加购） |
| `/login` `/register` | 登录 / 注册 |
| `/cart` | 购物车（加减、删除、结算下单） |
| `/orders` | 我的订单与状态 |
| `/admin/orders` | 管理员接单（待确认 / 已确认 / 已取消） |
| `/setup` | GitHub 存储令牌配置 |

---

## 五、订单通知

`.github/workflows/notify.yml` 每 10 分钟运行 `scripts/notify_new_orders.py`：

1. 扫描 `data/store/orders/*.json` 中 `status=pending` 且 `notified_at` 为空的订单
2. 组装文本（订单号、用户、菜品、时间）
3. 通过 QQ 官方机器人或企业微信应用消息推给管理员
4. 成功后把 `notified_at` 写回订单文件并提交

幂等：`notified_at` 去重，重复运行不会重复推送。

配置（仓库 Secrets）：`NOTIFY_CHANNEL=qq|wecom`，以及对应的 `QQ_BOT_APPID/QQ_BOT_SECRET/QQ_GROUP_ID` 或 `WECOM_CORP_ID/WECOM_AGENT_ID/WECOM_SECRET/WECOM_TO_USER`。

> QQ 群主动消息每月仅 4 条，只适合低频提醒；企业微信无此限制，推荐。

手动试跑：`python scripts/notify_new_orders.py --dry-run`

---

## 六、可选：FastAPI 后端模式

`app/` 是完整的 FastAPI + SQLAlchemy 实现（JWT + Argon2 + 管理员订单接口），用于需要「任意访客都能下单」的场景：

```bash
pip install -r requirements.txt
cp .env.example .env      # 配 DATABASE_URL(Neon) / SECRET_KEY / ADMIN_*
uvicorn app.main:app --reload
```

部署：`render.yaml` → Render 免费版，或用 Codespaces（`.devcontainer` 已自动起服务，端口 8000）。

---

## 七、构建与测试

```bash
python scripts/build_static_site.py --out site    # 产出 Pages 站点
pytest -q                                          # FastAPI 后端测试
```

Pages 部署：`.github/workflows/pages.yml`，push `main` 自动构建发布。

---

## 八、Secrets 清单

| Secret | 用途 |
| :--- | :--- |
| `XCF_COOKIE` / `DOUGUO_COOKIE` / `XIANGHA_COOKIE` | 爬虫遇到验证码时使用 |
| `SCRAPE_PROXY` | 爬虫代理（可选） |
| `NOTIFY_CHANNEL` | `qq` 或 `wecom` |
| `QQ_BOT_APPID` / `QQ_BOT_SECRET` / `QQ_GROUP_ID` | QQ 机器人 |
| `WECOM_CORP_ID` / `WECOM_AGENT_ID` / `WECOM_SECRET` / `WECOM_TO_USER` | 企业微信 |
| `RENDER_DEPLOY_HOOK` | Render 后端部署（可选） |
## 十三、菜品分类与自由搭配

- 每条菜谱带 `category`（家常菜 / 下饭菜 / 快手菜 / 素菜 / 凉菜 / 汤羹 / 粥品 / 早餐 / 午餐 / 晚餐 / 夜宵 / 下午茶 / 私房菜 / 农家菜 / 开胃菜 / 宴客菜 / 懒人食谱 / 二人世界 / 生日 / 宿舍 / 肉类 / 蛋奶 / 鱼类 / 水产 / 蔬菜 / 豆类 / 五谷杂粮 / 烘焙 / 主食 / 甜品）
- 首页分类胶囊一键筛选；接口 `GET /api/categories`、`GET /api/recipes?category=汤羹`
- **自由搭配** `/combo`：跨分类勾选菜品 → 自动合并食材清单（同名食材聚合用量）→ 一键加入购物车，或保存为搭配（写入 `data/store/combos/<id>.json`）

```bash
python scripts/scrape_recipes.py --source xiangha --pages 2 --new-pages 140 --limit 900
python scripts/backfill_categories.py --pages 4
```

## 十四、两阶段管道：按需索引 + 延迟详情

**阶段一（轻量索引，高频）** `scripts/build_index.py`
- 只抓分类页/最新页，提取 ID、标题、封面、分类、详情链接，不抓详情
- 产出 `data/index.json`（每条几百字节；7k 条≈3MB）
- 516 个列表页请求即可换来 7000+ 道菜的索引

**阶段二（按需详情，低频）** `scripts/enrich.py`
- 队列 `data/queue/<id>.json`（详情页点“抓取完整做法”自动写入）
- 抓取详情 HTML → gzip 存 `data/raw/xiangha/<id>.html.gz`
- 解析食材/步骤 → 回写 `data/index.json` 的 `has_detail`
- `--reparse` 可**离线重解析**已有 HTML（页面改版只需重跑解析，不再发请求）

**Workflow** `enrich.yml`：每 15 分钟 + 队列文件变更即触发，单次最多 60 条

```bash
python scripts/build_index.py --pages 8 --new-pages 300   # 扩索引（便宜）
python scripts/enrich.py --limit 60                       # 处理队列
python scripts/enrich.py --reparse                        # 离线重解析
```

## 十五、20 万条索引 / 分片加载 / recipe-scrapers 兜底

- **sitemap 批量发现**：`https://www.xiangha.cn/sitemap.xml` → 47 个分片，每片 1 万条 URL。
  `--sitemap-shards 20` 用 20 次请求即可拿到 20 万条索引（实测 28 秒）
- **分片加载**：站点 `data/index/manifest.json` + `data/index/shard-00X.json`（每片 1 万条）。
  首屏只拉第一片，浏览翻页按需拉下一片；分类/待补全筛选时才加载全量
- **待补全筛选**：首页“待补全 N”胶囊，走 `GET /api/recipes?detail=missing`
- **兜底解析**：`scripts/enrich.py` 先试 `recipe_scrapers.scrape_html(html, online=False)`，
  失败回退 BeautifulSoup 选择器；两者都只吃本地 HTML，不发请求
- **详情表分离**：`data/details.json`（{id: 食材/步骤/简介}），索引条目本身不含长文本

```bash
python scripts/build_index.py --sitemap-shards 20 --pages 8 --new-pages 300 --target 200000
python scripts/enrich.py --limit 60
```

## 十六、同名菜合并（做法1/做法2/…）+ 标题批量补全

- 构建时按**归一化菜名**分组（去括号、去空格、去“的做法/家常版/正宗”等后缀，小写化）
- 同名合并为一张卡片，卡片标注“N 种做法”；详情页用标签页展示 `做法1 / 做法2 / …`
- 实测：12,895 条有标题的菜谱合并为 **9,791 道菜**，其中 **1,852 道有 2 种以上做法**（回锅肉 7 种）
- 产物：`data/variants.json`（仅存多做法分组，约 1MB），索引条目带 `g`（组ID）与 `n`（做法数）
- **标题批量补全**：`scripts/fill_titles.py` 只写 `data/titles.json`（id→标题/封面/分类）与
  `data/index/backfill_state.json`（翻页游标），不再重写 30MB 的 index.json；
  `backfill_titles.yml` 每 4 小时跑 1500 页（并发 4），构建时合并进索引

---

## 十七、正式版：FastAPI 后端部署到 Render（主站）

> 当前仓库内已有两套形态：**Pages 静态浏览镜像**（只读，无需账号）+ **FastAPI 正式站**（完整功能）。
> 正式站上没有"存储设置"、不需要任何令牌：登录/购物车/订单/搭配全部走服务端 + Postgres。

### 一次性部署步骤（约 5 分钟）

1. **Neon 数据库**（免费）：打开 [neon.tech](https://neon.tech) → 用 GitHub 登录 → New Project → 复制 Connection String（形如 `postgresql://...?sslmode=require`）
2. **Render**（免费）：打开 [render.com](https://render.com) → 用 GitHub 登录 → New → **Blueprint** → 选择 `diancan` 仓库 → Apply
   （会自动读取 `render.yaml` 创建 Web Service，Start 命令 / 健康检查 / 环境变量骨架都配好了）
3. 在该 Service 的 **Environment** 里补 4 个变量后 Save：
   - `DATABASE_URL` = Neon 连接串
   - `ADMIN_USERNAME` / `ADMIN_EMAIL` / `ADMIN_PASSWORD`（首次启动且 users 表为空时自动建管理员）
4. 部署完成后打开 `https://recipe-hub-xxxx.onrender.com`（Render 会显示你的域名）：
   - 注册账号 → 浏览 20 万索引 → 加购 → 下单
   - 用管理员账号登录 → `/admin/orders` 确认/取消订单
5. **管理员通知**（可选）：GitHub 仓库 Secrets 里加
   - `NOTIFY_API_URL` = 你的 Render 域名
   - `ADMIN_USERNAME` / `ADMIN_PASSWORD`（notify 任务用它登录后端拉订单）
   - `NOTIFY_CHANNEL=wecom` + 企业微信三元组（或 QQ 机器人）
   → `notify.yml` 每 10 分钟把 pending 订单推给你（幂等，不重复）
6. **自动部署**：Render Blueprint 默认开启 Auto-Deploy，push 到 main 即自动发布；无需再配 Deploy Hook

### 说明
- 免费版闲置 15 分钟会休眠，首次访问约 30~60 秒唤醒；数据库（Neon）不受影响
- 菜谱索引（20 万条）在启动时载入内存（实测 189MB / 0.9s），免费实例 512MB 够用
- `/api/health` 为健康检查；`/api/store/status` 返回 `{"configured":true}`（前端据此不显示存储设置）
- Pages 镜像继续可用：只读浏览/搜索/做法合并/搭配清单；涉及账号的写操作请用正式站
