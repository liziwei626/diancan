# 🍳 菜谱小站 Recipe Hub

从 **下厨房 / 豆果美食 / 香哈** 采集文字菜谱与图片，建立本地菜谱库；提供带用户注册/登录、菜谱浏览、按食材反查、购物车/点餐/下单的 FastAPI Web 应用。**管理员账号接收并处理订单**，CI/CD 与定时任务由 GitHub Actions 驱动。

## 一、架构总览

> GitHub-hosted runner 不能接收外部 HTTP 请求，也没有跨 job 持久存储。因此 FastAPI **不在 Actions 中运行**；Actions 只负责测试、部署触发、定时抓取、订单轮询通知。

| 组件 | 运行位置 | 驱动方式 |
| :--- | :--- | :--- |
| 代码仓库 | GitHub | — |
| CI/CD（测试、部署） | GitHub Actions | push / schedule |
| 定时抓取菜谱 | GitHub Actions | schedule |
| **订单轮询与管理员通知** | GitHub Actions | schedule（每 10 分钟） |
| Web 服务（FastAPI） | **GitHub Codespaces**（`*.app.github.dev` 免费域名）或 Render 免费版 | 端口转发 / Deploy Hook |
| 数据库 | **Neon Postgres 免费版**（推荐）或 SQLite | — |

技术栈：FastAPI + uvicorn · SQLAlchemy 2 · JWT(HttpOnly Cookie) + Argon2 · 原生 HTML/CSS/JS。

## 二、目录结构

```
app/            FastAPI 应用（main/config/database/models/security/deps/seed/manage）
app/routers/    auth / recipes / cart / orders / admin
app/services/   notifier（QQ 机器人 / 企业微信）
scripts/        scrape_recipes.py · notify_new_orders.py
static/         前端页面 + css/js + images/recipes/
data/           seed_recipes.json
tests/          端到端测试
.devcontainer/  Codespaces 自动装依赖、起服务、转发 8000
.github/workflows/  ci / deploy / scrape / notify
render.yaml · requirements.txt · .env.example
```

## 三、用 GitHub 免费域名访问（Codespaces，`*.app.github.dev`）

仓库已内置 `.devcontainer`：创建 Codespace 后会自动 `pip install` 并启动 uvicorn，8000 端口公开转发，浏览器打开 `https://<codespace-name>-8000.app.github.dev` 即可访问。

手动方式：
1. 仓库页 → **Code → Codespaces → Create codespace on main**
2. 等待容器初始化，底部端口面板出现 `8000`（Recipe Hub）
3. 右键端口 → **Port Visibility → Public**，复制 `*.app.github.dev` 地址

默认演示账号（由 `.devcontainer/devcontainer.json` 注入，仅用于演示）：
- 管理员：`admin / admin12345`
- 普通用户：自行注册

### GitHub Pages 静态演示站（`*.github.io` 免费域名，无需后端）

push 到 `main` 后，Actions「Deploy Static Demo (GitHub Pages)」会自动构建 `scripts/build_static_site.py` 产出的静态演示站并发布到：

```
https://liziwei626.github.io/diancan/
```

首次启用只需一步：仓库 **Settings → Pages → Build and deployment → Source 选 GitHub Actions**，然后在 Actions 里 Re-run 该工作流（或任意 push 自动触发）。
> 私有仓库启用 Pages 需要 GitHub Pro；免费计划可将仓库设为 Public 后启用。该站为演示模式：前端全功能可用，数据由浏览器 `localStorage` 模拟（`static/js/demo-api.js`），顶部有明确提示；真实后端版本见上方 Codespaces/Render 方式。

## 四、本地运行

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 至少设置 SECRET_KEY、ADMIN_*
export $(grep -v '^#' .env | xargs)
uvicorn app.main:app --reload   # http://127.0.0.1:8000
```

本地 http 调试请设 `COOKIE_SECURE=False`。

管理命令：

```bash
python -m app.manage init-db
python -m app.manage seed-recipes
python -m app.manage create-admin
python scripts/scrape_recipes.py --source xiachufang --pages 1 --limit 10
python scripts/notify_new_orders.py
```

## 五、用户与管理员

- **users**：`id, username(UNIQUE), email(UNIQUE), password_hash, role('user'|'admin'), created_at`
- 管理员种子：首次启动且 `users` 为空时，按 `ADMIN_USERNAME / ADMIN_EMAIL / ADMIN_PASSWORD` 创建；未设置则跳过并告警。
- 权限：菜谱浏览/食材反查公开；购物车/下单/我的订单需登录；`/api/admin/*` 需 admin（否则 403）。

## 六、API 一览

| 方法 | 路径 | 说明 | 权限 |
| :--- | :--- | :--- | :--- |
| POST | `/api/auth/register` | 注册并登录 | 公开 |
| POST | `/api/auth/login` | 登录（写 HttpOnly Cookie） | 公开 |
| POST | `/api/auth/logout` | 登出 | 公开 |
| GET | `/api/auth/me` | 当前用户 | 公开 |
| GET | `/api/recipes` | 菜谱列表（`q`/`source`/分页） | 公开 |
| GET | `/api/recipes/search?ingredient=土豆` | 按食材反查 | 公开 |
| GET | `/api/recipes/{id}` | 菜谱详情 | 公开 |
| GET/POST | `/api/cart` | 查看/加入购物车 | 登录 |
| PATCH/DELETE | `/api/cart/{recipe_id}` | 改数量/删除 | 登录 |
| POST | `/api/orders` | 购物车结算下单 | 登录 |
| GET | `/api/orders` | 我的订单 | 登录 |
| GET | `/api/admin/orders` | 全部订单 | 管理员 |
| PATCH | `/api/admin/orders/{id}/status` | 确认/取消 | 管理员 |

页面：`/` · `/recipe?id=` · `/login` · `/register` · `/cart` · `/orders` · `/admin/orders`。

## 七、订单模型与管理员接收

- **orders**：`id, user_id, status('pending'|'confirmed'|'cancelled'), created_at, notified_at`
- **order_items**：`id, order_id, recipe_id, recipe_title, quantity`

管理员“接收订单”双通道：
1. **Web 后台** `/admin/orders`：按时间倒序展示，可确认/取消。
2. **即时推送**：QQ 机器人或企业微信（见下节）。**不使用邮件**。

## 八、管理员订单通知

### 触发方式：GitHub Actions 轮询（非 Web 内同步）
`scripts/notify_new_orders.py`：查 `status='pending' AND notified_at IS NULL` → 组装文本 → 发送 → 写 `notified_at`（幂等去重）。`notify.yml` 每 10 分钟执行一次，也支持手动触发。

### 通道一：QQ 官方机器人（q.qq.com）
私密群 + 机器人主动消息，端点 `POST /v2/groups/{group_id}/messages`。
**注意**：QQ 群主动消息每月仅 4 条，只适合低频提醒。

### 通道二：企业微信自建应用（推荐）
注册个人企业微信 → 自建应用 → 管理员微信添加为联系人。无“每月 4 条”限制。配置 `WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET / WECOM_TO_USER`，设 `NOTIFY_CHANNEL=wecom`。

### 通知文本示例
```
🍳 新订单提醒
订单号：#12
下单用户：user1
下单时间：2026-12-17 12:30:00
菜品清单：
  · 番茄炒蛋 × 2
  · 红烧土豆 × 1
合计：3 份
请到后台 /admin/orders 确认或取消订单。
```

## 九、部署到 Render（可选，`*.onrender.com` 免费域名）

1. Neon 创建免费 Postgres，复制连接串（含 `?sslmode=require`）。
2. Render → New → Blueprint，读取 `render.yaml`；或手动建 Web Service：
   - Build：`pip install -r requirements.txt`
   - Start：`uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health Check：`/api/health`
3. 填环境变量：`DATABASE_URL`、`SECRET_KEY`、`ADMIN_*`、通知相关；`COOKIE_SECURE=True`。
4. Render Deploy Hook → GitHub Secrets `RENDER_DEPLOY_HOOK`。
5. push 到 `main` 自动部署，或 Actions「Deploy to Render」手动触发。

> Render 免费版无持久磁盘：数据库必须用 Neon；图片随仓库持久化（见下节）。

## 十、图片持久化

采集脚本把图片存到 `static/images/recipes/`，数据库存相对文件名。`scrape.yml` 采集后会把新图片 commit 回仓库（`[skip ci]`），重新部署即带上图片。

## 十一、GitHub Actions 与 Secrets

| Workflow | 触发 | 作用 |
| :--- | :--- | :--- |
| `ci.yml` | push / PR | 安装依赖 + `pytest` |
| `deploy.yml` | push main / 手动 | 调用 Render Deploy Hook |
| `scrape.yml` | 每天 03:00 UTC / 手动 | 采集菜谱并提交图片 |
| `notify.yml` | 每 10 分钟 / 手动 | 轮询新订单并推送管理员 |

Secrets：`DATABASE_URL`、`SECRET_KEY`、`RENDER_DEPLOY_HOOK`、`NOTIFY_CHANNEL`、`QQ_BOT_APPID`、`QQ_BOT_SECRET`、`QQ_GROUP_ID`、`WECOM_CORP_ID`、`WECOM_AGENT_ID`、`WECOM_SECRET`、`WECOM_TO_USER`。

## 十二、测试

```bash
pytest -q
```

覆盖：健康检查、示例数据、按食材反查、注册/登录、购物车→下单、管理员权限与订单状态流转。