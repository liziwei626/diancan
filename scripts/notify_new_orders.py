"""GitHub Actions 定时任务：轮询新订单并推送给管理员。

两种模式：
1. API 模式（推荐，配合 Render 后端）：设置 NOTIFY_API_URL，
   脚本用 ADMIN_USERNAME/ADMIN_PASSWORD 登录后端，拉取 pending 订单，
   逐单推送后调用 /api/admin/orders/{id}/notified 标记，幂等去重。
2. 文件模式（Pages 静态镜像）：读取 data/store/orders/*.json。
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

import requests  # noqa: E402

from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Order  # noqa: E402
from app.services.notifier import build_order_message, send_notification  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("recipe_hub.notify")

API = (os.getenv("NOTIFY_API_URL") or "").rstrip("/")


def _api_message(o: dict) -> str:
    lines = ["🍳 新订单提醒", f"订单号：#{o['id']}", f"下单用户：{o.get('username') or '未知用户'}"]
    created = o.get("created_at")
    if created:
        lines.append(f"下单时间：{str(created)[:19].replace('T', ' ')}")
    lines.append("菜品清单：")
    total = 0
    for it in o.get("items", []):
        total += it.get("quantity", 1)
        lines.append(f"  · {it.get('recipe_title') or it.get('recipe_id')} × {it.get('quantity', 1)}")
    lines.append(f"合计：{total} 份")
    lines.append("请到后台 /admin/orders 确认或取消订单。")
    return "\n".join(lines)


def run_api_mode() -> int:
    admin_user = os.getenv("ADMIN_USERNAME")
    admin_pass = os.getenv("ADMIN_PASSWORD")
    if not (admin_user and admin_pass):
        logger.error("API 模式需要 ADMIN_USERNAME / ADMIN_PASSWORD")
        return 1
    s = requests.Session()
    r = s.post(f"{API}/api/auth/login",
               json={"username": admin_user, "password": admin_pass}, timeout=30)
    if r.status_code != 200:
        logger.error("登录后端失败 %s: %s", r.status_code, r.text[:200])
        return 1
    orders = s.get(f"{API}/api/admin/orders?status=pending", timeout=30).json()
    pending = [o for o in orders if not o.get("notified_at")]
    if not pending:
        logger.info("没有需要通知的新订单")
        return 0
    logger.info("发现 %s 个待通知订单", len(pending))
    sent = failed = 0
    for o in pending:
        if send_notification(_api_message(o)):
            s.post(f"{API}/api/admin/orders/{o['id']}/notified", timeout=30)
            sent += 1
            logger.info("订单 #%s 已通知", o["id"])
        else:
            failed += 1
            logger.warning("订单 #%s 通知失败，下次重试", o["id"])
    logger.info("本次完成：成功 %s，失败 %s", sent, failed)
    return 0 if failed == 0 else 2


def run_file_mode() -> int:
    init_db()
    db = SessionLocal()
    sent = failed = 0
    try:
        orders = (
            db.query(Order)
            .filter(Order.status == "pending", Order.notified_at.is_(None))
            .order_by(Order.id.asc())
            .all()
        )
        if not orders:
            logger.info("没有需要通知的新订单")
            return 0
        logger.info("发现 %s 个待通知订单", len(orders))
        for order in orders:
            if send_notification(build_order_message(order)):
                order.notified_at = datetime.now(timezone.utc)
                db.commit()
                sent += 1
            else:
                failed += 1
        logger.info("本次完成：成功 %s，失败 %s", sent, failed)
        return 0 if failed == 0 else 2
    finally:
        db.close()


def main() -> int:
    if API:
        return run_api_mode()
    return run_file_mode()


if __name__ == "__main__":
    sys.exit(main())