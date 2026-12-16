"""SQLAlchemy ORM 模型。"""
import json
from datetime import datetime

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from .database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(16), nullable=False, default="user")  # 'user' | 'admin'
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")
    cart_items = relationship("CartItem", back_populates="user", cascade="all, delete-orphan")

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class Recipe(Base):
    __tablename__ = "recipes"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False, index=True)
    source = Column(String(32), nullable=False, default="manual")  # xiachufang | douguo | xiangha | manual
    source_url = Column(String(1024), nullable=True)
    ingredients = Column(Text, nullable=False, default="[]")  # JSON 数组字符串
    steps = Column(Text, nullable=False, default="[]")  # JSON 数组字符串
    description = Column(Text, nullable=True)
    image_path = Column(String(512), nullable=True)  # 相对路径，如 "abc.jpg"
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # ---- 便捷访问器 ----
    @property
    def ingredients_list(self) -> list[str]:
        try:
            return json.loads(self.ingredients or "[]")
        except (ValueError, TypeError):
            return []

    @property
    def steps_list(self) -> list[str]:
        try:
            return json.loads(self.steps or "[]")
        except (ValueError, TypeError):
            return []

    def image_url(self) -> str | None:
        if not self.image_path:
            return None
        return f"/static/images/recipes/{self.image_path}"


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("user_id", "recipe_id", name="uq_cart_user_recipe"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recipe_id = Column(Integer, ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    quantity = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="cart_items")
    recipe = relationship("Recipe")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(16), nullable=False, default="pending")  # pending | confirmed | cancelled
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # 管理员通知时间，用于通知去重（幂等）
    notified_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    recipe_id = Column(Integer, ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True, index=True)
    # 冗余保存菜名，避免菜谱被删后订单信息丢失
    recipe_title = Column(String(255), nullable=True)
    quantity = Column(Integer, nullable=False, default=1)

    order = relationship("Order", back_populates="items")
    recipe = relationship("Recipe")
