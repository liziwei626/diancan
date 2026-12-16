"""Pydantic 数据模型（请求/响应）。"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


# ---------- 用户 / 认证 ----------
class UserRegister(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserLogin(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    role: str
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ---------- 菜谱 ----------
class RecipeOut(BaseModel):
    id: int
    title: str
    source: str
    source_url: str | None = None
    ingredients: list[str] = []
    steps: list[str] = []
    description: str | None = None
    image_url: str | None = None
    created_at: datetime | None = None


class RecipeBrief(BaseModel):
    id: int
    title: str
    source: str
    image_url: str | None = None


class RecipeList(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[RecipeOut]


# ---------- 购物车 ----------
class CartAdd(BaseModel):
    recipe_id: int
    quantity: int = Field(default=1, ge=1, le=99)


class CartUpdate(BaseModel):
    quantity: int = Field(ge=0, le=99)  # 0 表示删除


class CartItemOut(BaseModel):
    recipe_id: int
    title: str
    image_url: str | None = None
    quantity: int

    class Config:
        from_attributes = True


class CartOut(BaseModel):
    items: list[CartItemOut]
    total_quantity: int


# ---------- 订单 ----------
class OrderItemOut(BaseModel):
    recipe_id: int | None
    recipe_title: str | None
    quantity: int


class OrderOut(BaseModel):
    id: int
    status: str
    created_at: datetime | None = None
    items: list[OrderItemOut] = []

    class Config:
        from_attributes = True


class OrderStatusUpdate(BaseModel):
    status: Literal["pending", "confirmed", "cancelled"]
