"""GitHub Actions 定时任务：轮询新订单并推送给管理员。

幂等设计：
  1. 查询 status='pending' 且 notified_at IS NULL 的订单；
  2. 逐单组装通知文本并发送；
  3. 发送成功后把 notified_at 置为当前时间。
重复运行不会重复推送（notified_at 去重）。

用法:
    python scripts/notify_new_orders.py
"""
import os
import sys
from datetime import datetime, timezone

# 允许以 `python scripts/notify_new_orders.py` 直接运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Order  # noqa: E402
from app.services.notifier import build_order_message, send_notification  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("recipe_hub.notify")


def main() -> int:
    init_db()
    db = SessionLocal()
    sent = 0
    failed = 0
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
            message = build_order_message(order)
            ok = send_notification(message)
            if ok:
                order.notified_at = datetime.now(timezone.utc)
                db.commit()
                sent += 1
                logger.info("订单 #%s 已通知", order.id)
            else:
                failed += 1
                logger.warning("订单 #%s 通知失败，保持未通知状态，下次重试", order.id)
        logger.info("本次完成：成功 %s，失败 %s", sent, failed)
        return 0 if failed == 0 else 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
