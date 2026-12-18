"""菜谱浏览、搜索、按食材反查。数据来自文件索引（无需登录）。"""
from fastapi import APIRouter, Depends, HTTPException, Query

from ..recipe_store import store

router = APIRouter(prefix="/api/recipes", tags=["recipes"])


@router.get("")
def list_recipes(
    q: str | None = Query(default=None, description="按标题模糊搜索"),
    source: str | None = Query(default=None),
    category: str | None = Query(default=None),
    detail: str | None = Query(default=None, description="missing=待补全 ready=已补全"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    store.load()
    return store.list(page, page_size, category or "", q or "", source or "", detail or "")


@router.get("/search")
def search_by_ingredient(
    ingredient: str = Query(..., description="食材关键字，如 土豆"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    """按食材反查（仅在已补全详情的菜谱中检索）。"""
    store.load()
    return store.search_ingredient(ingredient, page, page_size)


@router.get("/categories")
def categories():
    store.load()
    return store.categories()


@router.get("/{recipe_id}")
def get_recipe(recipe_id: int):
    store.load()
    out = store.get(recipe_id)
    if not out:
        raise HTTPException(status_code=404, detail="菜谱不存在")
    return out