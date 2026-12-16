"""数据库引擎与会话工厂。

同时兼容 Neon Postgres 与 SQLite：
- Postgres 使用默认连接池；SQLite 关闭 check_same_thread 以便 FastAPI 多线程访问。
"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import settings

DATABASE_URL = settings.database_url_normalized()

_connect_args: dict = {}
if DATABASE_URL.startswith("sqlite"):
    _connect_args = {"check_same_thread": False}
    # 确保 sqlite 文件目录存在
    if ":///" in DATABASE_URL:
        _path = DATABASE_URL.split(":///", 1)[1]
        _dir = os.path.dirname(os.path.abspath(_path))
        if _dir:
            os.makedirs(_dir, exist_ok=True)

engine = create_engine(
    DATABASE_URL,
    connect_args=_connect_args,
    pool_pre_ping=True,  # 避免 Neon 自动挂起后连接失效
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

Base = declarative_base()


def get_db():
    """FastAPI 依赖：每请求一个会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """建表（幂等）。"""
    from . import models  # noqa: F401  确保模型已注册到 Base.metadata

    Base.metadata.create_all(bind=engine)
