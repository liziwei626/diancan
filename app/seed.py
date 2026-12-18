"""启动引导：目录与管理员种子。菜谱数据来自文件索引，不再写库。"""
import logging
import os

from sqlalchemy.orm import Session

from .config import settings
from .models import User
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
            "跳过管理员创建。可在 Render 环境变量中配置后重启。"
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