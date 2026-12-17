"""FastAPI 应用入口。"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import SessionLocal, get_db, init_db
from .routers import admin, auth, cart, orders, recipes
from .seed import ensure_dirs, load_seed_recipes, seed_admin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("recipe_hub")


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    init_db()
    db = SessionLocal()
    try:
        seed_admin(db)
        n = load_seed_recipes(db)
        if n:
            logger.info("载入示例菜谱 %s 条", n)
    finally:
        db.close()
    logger.info("应用启动完成 (ENV=%s, DB=%s)", settings.ENV, "sqlite" if settings.is_sqlite() else "postgres")
    yield


app = FastAPI(title=settings.APP_NAME, version="1.0.0", lifespan=lifespan)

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
app.include_router(admin.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.APP_NAME}


@app.get("/api/categories")
def categories(db=Depends(get_db)):
    from collections import Counter

    from .models import Recipe

    rows = db.query(Recipe.category).all()
    c = Counter((r[0] or "其他") for r in rows)
    items = [{"name": k, "count": v} for k, v in c.most_common()]
    return {"total": len(rows), "items": items}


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


@app.get("/orders", include_in_schema=False)
def orders_page():
    return _page("orders.html")


@app.get("/admin/orders", include_in_schema=False)
def admin_orders_page():
    return _page("admin.html")


@app.get("/combo", include_in_schema=False)
def combo_page():
    return _page("combo.html")