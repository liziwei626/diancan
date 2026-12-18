"""管理员接口：查看全部订单、确认/取消订单。仅 admin。"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_admin
from ..models import Order, User
from ..schemas import OrderItemOut, OrderOut, OrderStatusUpdate
router = APIRouter(prefix="/api/admin", tags=["admin"])


def _admin_order_to_out(order: Order) -> dict:
    return {
        "id": order.id,
        "user_id": order.user_id,
        "username": order.user.username if order.user else None,
        "status": order.status,
        "created_at": order.created_at,
        "notified_at": order.notified_at,
        "items": [
            {
                "recipe_id": i.recipe_id,
                "recipe_title": i.recipe_title,
                "quantity": i.quantity,
            }
            for i in order.items
        ],
    }


@router.get("/orders")
def list_all_orders(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    status: str | None = Query(default=None, description="pending/confirmed/cancelled，留空为全部"),
):
    query = db.query(Order)
    if status:
        query = query.filter(Order.status == status)
    orders = query.order_by(Order.created_at.desc(), Order.id.desc()).all()
    return [_admin_order_to_out(o) for o in orders]


@router.patch("/orders/{order_id}/status", response_model=OrderOut)
def update_order_status(
    order_id: int,
    payload: OrderStatusUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")
    order.status = payload.status
    db.commit()
    db.refresh(order)
    return OrderOut(
        id=order.id,
        status=order.status,
        created_at=order.created_at,
        items=[
            OrderItemOut(
                recipe_id=i.recipe_id,
                recipe_title=i.recipe_title,
                quantity=i.quantity,
            )
            for i in order.items
        ],
    )


@router.post("/orders/{order_id}/notified")
def mark_order_notified(
    order_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """标记订单已通知管理员（notify 任务去重用）。"""
    from datetime import datetime, timezone

    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.notified_at is None:
        order.notified_at = datetime.now(timezone.utc)
        db.commit()
    return {"id": order.id, "notified": True}