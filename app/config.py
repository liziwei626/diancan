"""集中式配置。

所有敏感信息均通过环境变量注入，代码中不硬编码任何密码/密钥。
"""
import os


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    """运行期配置。在进程启动时读取一次环境变量。"""

    # ----- 基础 -----
    APP_NAME: str = os.getenv("APP_NAME", "菜谱小站 Recipe Hub")
    ENV: str = os.getenv("ENV", "production")

    # ----- 数据库 -----
    # 优先 Neon Postgres：DATABASE_URL=postgresql://user:pass@host/db?sslmode=require
    # 本地/回退：sqlite:///./recipe_hub.db
    # 空字符串（如 Actions 中未配置的 secret）按未设置处理，回退到 SQLite
    DATABASE_URL: str = os.getenv("DATABASE_URL") or "sqlite:///./recipe_hub.db"

    # ----- 认证 -----
    SECRET_KEY: str = os.getenv("SECRET_KEY") or "dev-insecure-secret-change-me"
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(
        os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24 * 7))
    )  # 默认 7 天
    COOKIE_NAME: str = os.getenv("COOKIE_NAME", "recipe_token")
    # 生产环境（HTTPS）应为 True，本地 http 调试可设 False
    COOKIE_SECURE: bool = _bool(os.getenv("COOKIE_SECURE"), default=True)
    COOKIE_SAMESITE: str = os.getenv("COOKIE_SAMESITE", "lax")

    # ----- 管理员种子 -----
    ADMIN_USERNAME: str | None = os.getenv("ADMIN_USERNAME") or None
    ADMIN_EMAIL: str | None = os.getenv("ADMIN_EMAIL") or None
    ADMIN_PASSWORD: str | None = os.getenv("ADMIN_PASSWORD") or None

    # ----- 资源路径 -----
    BASE_DIR: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    STATIC_DIR: str = os.path.join(BASE_DIR, "static")
    IMAGE_DIR: str = os.path.join(BASE_DIR, "static", "images", "recipes")
    IMAGE_URL_PREFIX: str = "/static/images/recipes/"

    # ----- 管理员订单通知 -----
    # 'qq' | 'wecom' | 'none'
    NOTIFY_CHANNEL: str = os.getenv("NOTIFY_CHANNEL") or "none"

    # QQ 官方机器人（q.qq.com）
    QQ_BOT_APPID: str | None = os.getenv("QQ_BOT_APPID") or None
    QQ_BOT_SECRET: str | None = os.getenv("QQ_BOT_SECRET") or None
    QQ_GROUP_ID: str | None = os.getenv("QQ_GROUP_ID") or None
    QQ_API_BASE: str = os.getenv("QQ_API_BASE", "https://bots.qq.com")

    # 企业微信自建应用
    WECOM_CORP_ID: str | None = os.getenv("WECOM_CORP_ID") or None
    WECOM_AGENT_ID: str | None = os.getenv("WECOM_AGENT_ID") or None
    WECOM_SECRET: str | None = os.getenv("WECOM_SECRET") or None
    WECOM_TO_USER: str = os.getenv("WECOM_TO_USER") or "@all"
    WECOM_API_BASE: str = os.getenv("WECOM_API_BASE", "https://qyapi.weixin.qq.com")

    def database_url_normalized(self) -> str:
        """归一化 Neon/Render/Heroku 连接串：
        - postgres:// → postgresql://
        - 剥掉 psycopg2 不支持的参数（channel_binding 等）
        """
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        url = self.DATABASE_URL
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        parts = urlsplit(url)
        if parts.scheme.startswith("postgres"):
            keep = [(k, v) for k, v in parse_qsl(parts.query) if k != "channel_binding"]
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(keep), parts.fragment))
        return url

    def is_sqlite(self) -> bool:
        return self.database_url_normalized().startswith("sqlite")


settings = Settings()