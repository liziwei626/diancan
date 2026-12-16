"""应用启动时的引导逻辑：建表、图片目录、管理员种子、示例数据。"""
import json
import logging
import os

from sqlalchemy.orm import Session

from .config import settings
from .models import Recipe, User
from .security import hash_password

logger = logging.getLogger("recipe_hub.seed")


def ensure_dirs() -> None:
    os.makedirs(settings.IMAGE_DIR, exist_ok=True)


def seed_admin(db: Session) -> None:
    """仅当 users 表为空时，按环境变量创建管理员。不硬编码密码。"""
    if db.query(User).count() > 0:
        return

    if not (settings.ADMIN_USERNAME and settings.ADMIN_EMAIL and settings.ADMIN_PASSWORD):
        logger.warning(
            "users 表为空但未设置 ADMIN_USERNAME/ADMIN_EMAIL/ADMIN_PASSWORD，"
            "跳过管理员创建。可运行 `python -m app.manage create-admin` 手动补建。"
        )
        return

    admin = User(
        username=settings.ADMIN_USERNAME,
        email=settings.ADMIN_EMAIL,
        password_hash=hash_password(settings.ADMIN_PASSWORD),
        role="admin",
    )
    db.add(admin)
    db.commit()
    logger.info("已创建管理员账号: %s", settings.ADMIN_USERNAME)


def load_seed_recipes(db: Session, path: str | None = None) -> int:
    """从 data/seed_recipes.json 载入示例菜谱（幂等：按 source_url/title 去重）。"""
    if path is None:
        path = os.path.join(settings.BASE_DIR, "data", "seed_recipes.json")
    if not os.path.exists(path):
        return 0
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    created = 0
    for item in data:
        title = item.get("title")
        source = item.get("source", "manual")
        exists = db.query(Recipe).filter(Recipe.title == title, Recipe.source == source).first()
        if exists:
            continue
        db.add(
            Recipe(
                title=title,
                source=source,
                source_url=item.get("source_url"),
                ingredients=json.dumps(item.get("ingredients", []), ensure_ascii=False),
                steps=json.dumps(item.get("steps", []), ensure_ascii=False),
                description=item.get("description"),
                image_path=item.get("image_path"),
            )
        )
        created += 1
    if created:
        db.commit()
    return created
