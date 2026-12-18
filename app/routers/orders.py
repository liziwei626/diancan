"""下单与查看自己的订单。需要登录。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_user
from ..models import CartItem, Order, OrderItem, User
from ..recipe_store import store
from ..schemas import OrderItemOut, OrderOut

router = APIRouter(prefix="/api/orders", tags=["orders"])


def _order_to_out(order: Order) -> OrderOut:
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


@router.post("", response_model=OrderOut, status_code=201)
def create_order(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """把当前购物车结算为一个 pending 订单，并清空购物车。

    订单写入后 notified_at 为 NULL，由 notify 任务轮询推送给管理员。
    """
    store.load()
    cart_rows = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if not cart_rows:
        raise HTTPException(status_code=400, detail="购物车是空的")

    order = Order(user_id=user.id, status="pending")
    db.add(order)
    db.flush()

    for ci in cart_rows:
        e = store.by_id.get(ci.recipe_id)
        db.add(
            OrderItem(
                order_id=order.id,
                recipe_id=ci.recipe_id,
                recipe_title=(e.get("title") if e else None),
                quantity=ci.quantity,
            )
        )
        db.delete(ci)

    db.commit()
    db.refresh(order)
    return _order_to_out(order)


@router.get("", response_model=list[OrderOut])
def list_my_orders(db: Session = Depends(get_db), user: User = Depends(require_user)):
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.id.desc())
        .all()
    )
    return [_order_to_out(o) for o in orders]


@router.get("/{order_id}", response_model=OrderOut)
def get_my_order(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    order = db.get(Order, order_id)
    if not order or order.user_id != user.id:
        raise HTTPException(status_code=404, detail="订单不存在")
    return _order_to_out(order)