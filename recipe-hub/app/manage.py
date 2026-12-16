"""命令行管理入口。

用法:
    python -m app.manage create-admin    # 按环境变量补建管理员
    python -m app.manage seed-recipes    # 载入 data/seed_recipes.json
    python -m app.manage init-db         # 仅建表
"""
import argparse
import logging
import sys

from .config import settings
from .database import SessionLocal, init_db
from .models import User
from .security import hash_password
from .seed import load_seed_recipes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("recipe_hub.manage")


def cmd_create_admin() -> int:
    if not (settings.ADMIN_USERNAME and settings.ADMIN_EMAIL and settings.ADMIN_PASSWORD):
        logger.error("缺少 ADMIN_USERNAME / ADMIN_EMAIL / ADMIN_PASSWORD 环境变量")
        return 1
    init_db()
    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.username == settings.ADMIN_USERNAME).first()
        if existing:
            existing.role = "admin"
            existing.email = settings.ADMIN_EMAIL
            existing.password_hash = hash_password(settings.ADMIN_PASSWORD)
            db.commit()
            logger.info("已更新管理员: %s", settings.ADMIN_USERNAME)
            return 0
        db.add(
            User(
                username=settings.ADMIN_USERNAME,
                email=settings.ADMIN_EMAIL,
                password_hash=hash_password(settings.ADMIN_PASSWORD),
                role="admin",
            )
        )
        db.commit()
        logger.info("已创建管理员: %s", settings.ADMIN_USERNAME)
        return 0
    finally:
        db.close()


def cmd_seed_recipes() -> int:
    init_db()
    db = SessionLocal()
    try:
        n = load_seed_recipes(db)
        logger.info("载入示例菜谱 %s 条", n)
        return 0
    finally:
        db.close()


def cmd_init_db() -> int:
    init_db()
    logger.info("建表完成")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recipe Hub 管理命令")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create-admin", help="按环境变量创建/更新管理员")
    sub.add_parser("seed-recipes", help="载入示例菜谱")
    sub.add_parser("init-db", help="创建数据库表")
    args = parser.parse_args(argv)

    if args.command == "create-admin":
        return cmd_create_admin()
    if args.command == "seed-recipes":
        return cmd_seed_recipes()
    if args.command == "init-db":
        return cmd_init_db()
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
