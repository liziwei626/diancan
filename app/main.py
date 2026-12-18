"""FastAPI 应用入口。

- 静态页面（static/*.html）+ 图片
- /api/* ：菜谱（文件索引）+ 账号/购物车/订单/搭配（Postgres）
- 启动时建表、按环境变量种子管理员
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import SessionLocal, init_db
from .routers import admin, auth, cart, combos, orders, recipes
from .recipe_store import store
from .seed import ensure_dirs, seed_admin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("recipe_hub")


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    init_db()
    db = SessionLocal()
    try:
        seed_admin(db)
    finally:
        db.close()
    store.load()
    cats = store.categories()
    logger.info(
        "应用启动完成 (ENV=%s, DB=%s) 菜谱索引 %d 条 / 合并 %d 道 / 详情 %d 条",
        settings.ENV,
        "sqlite" if settings.is_sqlite() else "postgres",
        cats["total"],
        cats["group_count"],
        cats["detail_count"],
    )
    yield


app = FastAPI(title=settings.APP_NAME, version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(recipes.router)
app.include_router(cart.router)
app.include_router(orders.router)
app.include_router(combos.router)
app.include_router(admin.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.APP_NAME, "storage": "postgres" if not settings.is_sqlite() else "sqlite"}


@app.get("/api/store/status")
def store_status():
    # 正式后端：账号/订单直接可用，前端无需任何令牌
    return {"configured": True, "backend": True}


@app.get("/api/categories")
def categories():
    store.load()
    return store.categories()


@app.get("/api/queue")
def queue_hint():
    return {"queued": True, "note": "后台任务会自动补全菜谱详情"}


@app.post("/api/queue")
def queue_post(payload: dict = None):
    return {"queued": True, "note": "后台任务会自动补全菜谱详情"}


app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")


def _page(filename: str) -> FileResponse:
    return FileResponse(os.path.join(settings.STATIC_DIR, filename))


@app.get("/", include_in_schema=False)
def index():
    return _page("index.html")


@app.get("/recipe", include_in_schema=False)
def recipe_page():
    return _page("recipe.html")


@app.get("/login", include_in_schema=False)
def login_page():
    return _page("login.html")


@app.get("/register", include_in_schema=False)
def register_page():
    return _page("register.html")


@app.get("/cart", include_in_schema=False)
def cart_page():
    return _page("cart.html")


@app.get("/combo", include_in_schema=False)
def combo_page():
    return _page("combo.html")


@app.get("/orders", include_in_schema=False)
def orders_page():
    return _page("orders.html")


@app.get("/admin/orders", include_in_schema=False)
def admin_orders_page():
    return _page("admin.html")


@app.get("/setup", include_in_schema=False)
def setup_page():
    # 兼容旧链接：正式站无需配置令牌
    return _page("index.html")