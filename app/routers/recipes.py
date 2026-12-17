"""菜谱浏览、搜索、按食材反查。无需登录。"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Recipe
from ..schemas import RecipeList, RecipeOut
from ._utils import recipe_to_out

router = APIRouter(prefix="/api/recipes", tags=["recipes"])


@router.get("", response_model=RecipeList)
def list_recipes(
    db: Session = Depends(get_db),
    q: str | None = Query(default=None, description="按标题/简介模糊搜索"),
    source: str | None = Query(default=None, description="来源过滤"),
    category: str | None = Query(default=None, description="分类过滤"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    query = db.query(Recipe)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Recipe.title.ilike(like), Recipe.description.ilike(like)))
    if source:
        query = query.filter(Recipe.source == source)
    if category:
        query = query.filter(Recipe.category == category)

    total = query.count()
    items = (
        query.order_by(Recipe.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return RecipeList(
        total=total,
        page=page,
        page_size=page_size,
        items=[recipe_to_out(r) for r in items],
    )


@router.get("/search", response_model=RecipeList)
def search_by_ingredient(
    db: Session = Depends(get_db),
    ingredient: str = Query(..., description="食材关键字，如 土豆"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    """按食材反查：匹配 ingredients JSON 文本中包含该关键字的菜谱。"""
    like = f"%{ingredient}%"
    query = db.query(Recipe).filter(Recipe.ingredients.ilike(like))
    total = query.count()
    items = (
        query.order_by(Recipe.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return RecipeList(
        total=total,
        page=page,
        page_size=page_size,
        items=[recipe_to_out(r) for r in items],
    )


@router.get("/{recipe_id}", response_model=RecipeOut)
def get_recipe(recipe_id: int, db: Session = Depends(get_db)):
    recipe = db.get(Recipe, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="菜谱不存在")
    return recipe_to_out(recipe)