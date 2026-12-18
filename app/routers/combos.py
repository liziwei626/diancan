"""自由搭配（套餐）：跨分类选菜、合并食材、保存到数据库。需要登录。"""
import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_user
from ..models import Combo, User
from ..recipe_store import store

router = APIRouter(prefix="/api/combos", tags=["combos"])


def _combo_out(c: Combo) -> dict:
    return {
        "id": c.id,
        "username": c.user.username if c.user else None,
        "title": c.title,
        "items": json.loads(c.items_json or "[]"),
        "created_at": c.created_at,
    }


@router.get("")
def list_combos(db: Session = Depends(get_db), user: User = Depends(require_user)):
    rows = (
        db.query(Combo)
        .filter(Combo.user_id == user.id)
        .order_by(Combo.id.desc())
        .all()
    )
    return [_combo_out(c) for c in rows]


@router.post("", status_code=201)
def create_combo(
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    store.load()
    ids = payload.get("recipe_ids") or []
    if not ids:
        raise HTTPException(status_code=400, detail="请至少选择一道菜")
    items = []
    for rid in ids:
        e = store.by_id.get(int(rid))
        items.append({
            "recipe_id": int(rid),
            "title": (e.get("title") if e else None) or f"菜谱 #{rid}",
            "category": (e.get("category") if e else None) or "其他",
        })
    combo = Combo(
        user_id=user.id,
        title=str(payload.get("title") or "我的搭配")[:255],
        items_json=json.dumps(items, ensure_ascii=False),
    )
    db.add(combo)
    db.commit()
    db.refresh(combo)
    return _combo_out(combo)


@router.delete("/{combo_id}")
def delete_combo(
    combo_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    combo = db.get(Combo, combo_id)
    if not combo or combo.user_id != user.id:
        raise HTTPException(status_code=404, detail="搭配不存在")
    db.delete(combo)
    db.commit()
    return {"detail": "已删除"}