# 🍳 菜谱小站 Recipe Hub

从 **下厨房 / 豆果美食 / 香哈** 采集文字菜谱与图片，建立本地菜谱库；提供带用户注册/登录、菜谱浏览、按食材反查、购物车/点餐/下单的 FastAPI Web 应用。**管理员账号接收并处理订单**，全程由 GitHub Actions 驱动 CI/CD 与定时任务，Web 服务部署到 Render 免费版。

---

## 一、架构总览

> GitHub-hosted runner 不能接收外部 HTTP 请求，也没有跨 job 持久存储。因此 FastAPI **不在 Actions 中运行**，而是部署到 Render；Actions 只负责测试、部署触发、定时抓取、订单轮询通知。

| 组件 | 运行位置 | 驱动方式 |
| :--- | :--- | :--- |
| 代码仓库 | GitHub | — |
| CI/CD（测试、部署） | GitHub Actions | push / schedule |
| 定时抓取菜谱 | GitHub Actions | schedule |
| **订单轮询与管理员通知** | GitHub Actions | schedule（每 10 分钟） |
| Web 服务（FastAPI） | **Render 免费版** | Actions 触发 Deploy Hook |
| 数据库 | **Neon Postgres 免费版**（推荐）或 SQLite + actions/cache | — |

技术栈：FastAPI + uvicorn · SQLAlchemy 2 · JWT(HttpOnly Cookie) + Argon2 · 原生 HTML/CSS/JS。

---

## 二、目录结构

```
recipe-hub/
├─ app/
│  ├─ main.py            # FastAPI 入口、静态托管、启动引导
│  ├─ config.py          # 环境变量配置
│  ├─ database.py        # 引擎/会话（Postgres 与 SQLite 兼容）
│  ├─ models.py          # User / Recipe / CartItem / Order / OrderItem
│  ├─ schemas.py         # Pydantic 模型
│  ├─ security.py        # Argon2 哈希 + JWT
│  ├─ deps.py            # get_current_user / require_user / require_admin
│  ├─ seed.py            # 管理员种子 + 示例菜谱载入
│  ├─ manage.py          # 命令行：create-admin / seed-recipes / init-db
│  ├─ routers/           # auth / recipes / cart / orders / admin
│  └─ services/notifier.py  # QQ 机器人 / 企业微信 通知
├─ scripts/
│  ├─ scrape_recipes.py     # 采集脚本
│  └─ notify_new_orders.py  # 订单轮询通知脚本
├─ static/                  # 前端页面 + css/js + images/recipes/
├─ data/seed_recipes.json   # 示例菜谱
├─ tests/test_api.py        # 端到端测试
├─ .github/workflows/       # ci / deploy / scrape / notify
├─ render.yaml              # Render Blueprint
├─ requirements.txt
└─ .env.example
```

---

## 三、本地运行

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 复制并填写环境变量
cp .env.example .env
# 至少设置 SECRET_KEY、ADMIN_*，DATABASE_URL 可先留空用 SQLite
export $(grep -v '^#' .env | xargs)   # 或使用 direnv / python-dotenv

# 启动（首次启动自动建表、创建管理员、载入示例菜谱）
uvicorn app.main:app --reload
# 打开 http://127.0.0.1:8000
```

本地 http 调试请设置 `COOKIE_SECURE=False`，否则浏览器不会在 http 下发送 Cookie。

手动管理：

```bash
python -m app.manage init-db        # 仅建表
python -m app.manage seed-recipes   # 载入示例菜谱
python -m app.manage create-admin   # 按 ADMIN_* 环境变量补建管理员
python scripts/scrape_recipes.py --source xiachufang --pages 1 --limit 10
python scripts/notify_new_orders.py
```

---

## 四、用户与管理员

- **users**：`id, username(UNIQUE), email(UNIQUE), password_hash, role('user'|'admin'), created_at`
- 管理员种子：应用首次启动且 `users` 表为空时，按 `ADMIN_USERNAME / ADMIN_EMAIL / ADMIN_PASSWORD` 创建；未设置则跳过并打印警告。
- 权限：
  - 菜谱浏览、按食材反查：无需登录
  - 购物车 / 下单 / 我的订单：需登录
  - `GET /api/admin/orders`、`PATCH /api/admin/orders/{id}/status`：需 admin，否则 403

---

## 五、API 一览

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

页面：`/`（首页）· `/recipe?id=`（详情）· `/login` · `/register` · `/cart` · `/orders` · `/admin/orders`（后台）。

---

## 六、订单模型与管理员接收

- **orders**：`id, user_id, status('pending'|'confirmed'|'cancelled'), created_at, notified_at`
- **order_items**：`id, order_id, recipe_id, recipe_title, quantity`

管理员“接收订单”双通道：

1. **Web 后台** `/admin/orders`：按时间倒序展示订单，可确认/取消。
2. **即时推送**：QQ 机器人或企业微信（见下节）。**不使用邮件**。

---

## 七、管理员订单通知（QQ / 企业微信）

### 触发方式：GitHub Actions 轮询（非 Web 内同步）
`scripts/notify_new_orders.py`：
1. 查询 `status='pending' AND notified_at IS NULL` 的订单；
2. 组装通知文本（订单号、用户、菜品清单、时间）；
3. 调用 QQ / 企微 API 发送；
4. 成功后写入 `notified_at`（**幂等去重，重复运行不重复推送**）。

`.github/workflows/notify.yml`：`cron '*/10 * * * *'`（每 10 分钟）+ `workflow_dispatch`。

### 通道一：QQ 官方机器人（q.qq.com）
私密群 + 机器人主动消息，端点为 `POST /v2/groups/{group_id}/messages`。
**注意**：QQ 群主动消息每月仅 4 条，只适合低频提醒，勿做逐单实时推送。

### 通道二：企业微信自建应用（推荐）
注册个人企业微信 → 自建应用 → 管理员微信添加该应用为联系人。
无“每月 4 条”硬限制，适合订单通知。配置 `WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET / WECOM_TO_USER`，并设 `NOTIFY_CHANNEL=wecom`。

### 通知文本示例
```
🍳 新订单提醒
订单号：#12
下单用户：user1
下单时间：2026-12-16 12:30:00
菜品清单：
  · 番茄炒蛋 × 2
  · 红烧土豆 × 1
合计：3 份
请到后台 /admin/orders 确认或取消订单。
```

---

## 八、部署到 Render（免费版）

1. 在 **Neon** 创建免费 Postgres，复制连接串（含 `?sslmode=require`）。
2. Render → New → Blueprint，选择本仓库（读取 `render.yaml`），或手动建 Web Service：
   - Build：`pip install -r requirements.txt`
   - Start：`uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health Check：`/api/health`
3. 在 Render 填环境变量：`DATABASE_URL`、`SECRET_KEY`、`ADMIN_*`、通知相关变量；`COOKIE_SECURE=True`。
4. 复制 Render 的 **Deploy Hook** 地址 → GitHub 仓库 Secrets `RENDER_DEPLOY_HOOK`。
5. push 到 `main` 自动触发部署；或用 Actions「Deploy to Render」手动触发。

> Render 免费版无持久磁盘：**数据库必须用 Neon**；图片文件随仓库提交持久化（见下节）。若坚持 SQLite，见第十节补偿逻辑。

---

## 九、图片持久化

采集脚本把图片存到 `static/images/recipes/`，数据库只存相对文件名。Render 重启会丢失磁盘文件，因此 `scrape.yml` 在采集后会把新图片 **commit 回仓库**（`[skip ci]`），Render 重新部署时即带上图片。也可改用 GitHub Release 归档图片。

---

## 十、SQLite 模式的补偿逻辑（可选，不推荐）

若不用 Neon：
- 数据库文件 `recipe_hub.db` 通过 `actions/cache` 在 scrape / notify 任务间备份与恢复（见两个 workflow 的 cache 步骤）。
- 缺点：Web 服务（Render）与 Actions 不共享该文件，多实例写入有冲突风险；**仅适合本地或单点演示**。生产请用 Neon。

---

## 十一、GitHub Actions 与所需 Secrets

| Workflow | 触发 | 作用 |
| :--- | :--- | :--- |
| `ci.yml` | push / PR | 安装依赖 + `pytest` |
| `deploy.yml` | push main / 手动 | 调用 Render Deploy Hook |
| `scrape.yml` | 每天 03:00 UTC / 手动 | 采集菜谱并提交图片 |
| `notify.yml` | 每 10 分钟 / 手动 | 轮询新订单并推送管理员 |

需要配置的 Secrets：`DATABASE_URL`、`SECRET_KEY`、`RENDER_DEPLOY_HOOK`、`NOTIFY_CHANNEL`、`QQ_BOT_APPID`、`QQ_BOT_SECRET`、`QQ_GROUP_ID`、`WECOM_CORP_ID`、`WECOM_AGENT_ID`、`WECOM_SECRET`、`WECOM_TO_USER`。

---

## 十二、测试

```bash
pytest -q
```

覆盖：健康检查、示例数据、按食材反查、注册/登录、购物车→下单、管理员权限与订单状态流转。
