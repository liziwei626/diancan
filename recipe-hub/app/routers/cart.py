"""购物车。需要登录。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_user
from ..models import CartItem, Recipe, User
from ..schemas import CartAdd, CartItemOut, CartOut, CartUpdate

router = APIRouter(prefix="/api/cart", tags=["cart"])


def _build_cart(db: Session, user_id: int) -> CartOut:
    rows = (
        db.query(CartItem)
        .filter(CartItem.user_id == user_id)
        .order_by(CartItem.id.asc())
        .all()
    )
    items: list[CartItemOut] = []
    for ci in rows:
        recipe = db.get(Recipe, ci.recipe_id)
        items.append(
            CartItemOut(
                recipe_id=ci.recipe_id,
                title=recipe.title if recipe else "(已下架)",
                image_url=recipe.image_url() if recipe else None,
                quantity=ci.quantity,
            )
        )
    return CartOut(items=items, total_quantity=sum(i.quantity for i in items))


@router.get("", response_model=CartOut)
def get_cart(db: Session = Depends(get_db), user: User = Depends(require_user)):
    return _build_cart(db, user.id)


@router.post("", response_model=CartOut)
def add_to_cart(
    payload: CartAdd,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    recipe = db.get(Recipe, payload.recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="菜谱不存在")

    item = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.recipe_id == payload.recipe_id)
        .first()
    )
    if item:
        item.quantity = min(item.quantity + payload.quantity, 99)
    else:
        item = CartItem(user_id=user.id, recipe_id=payload.recipe_id, quantity=payload.quantity)
        db.add(item)
    db.commit()
    return _build_cart(db, user.id)


@router.patch("/{recipe_id}", response_model=CartOut)
def update_cart_item(
    recipe_id: int,
    payload: CartUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    item = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.recipe_id == recipe_id)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="购物车中没有该菜谱")
    if payload.quantity == 0:
        db.delete(item)
    else:
        item.quantity = payload.quantity
    db.commit()
    return _build_cart(db, user.id)


@router.delete("/{recipe_id}", response_model=CartOut)
def remove_cart_item(
    recipe_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    item = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.recipe_id == recipe_id)
        .first()
    )
    if item:
        db.delete(item)
        db.commit()
    return _build_cart(db, user.id)
