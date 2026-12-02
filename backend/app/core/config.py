"""运行时配置。

通过环境变量或 ``.env`` 文件注入，全部字段有默认值便于本地开发。
生产环境用 Docker Secret 或云厂商密钥管理覆盖。
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- App ---
    APP_NAME: str = "travel-guide-api"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True
    CORS_ORIGINS: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    # --- Database ---
    DATABASE_URL: str = "sqlite+aiosqlite:///./dev.db"  # 开发用 SQLite；生产 Postgres
    DATABASE_ECHO: bool = False

    # --- Redis ---
    REDIS_URL: str = "redis://localhost:6379/0"

    # --- Map Provider (v1 支持 amap；M1 离线开发默认使用内置 fixture) ---
    MAP_PROVIDER: str = "amap"  # fixture | amap
    # 通过 .env / 环境变量注入；留空时 get_provider 自动回退 fixture
    AMAP_WEB_KEY: str = ""
    # 前端 JS API 2.0：留空时前端使用内置 SVG 地图（离线开发）
    AMAP_JS_KEY: str = ""
    AMAP_SECURITY_CODE: str = ""

    # --- Unsplash（景点配图，v2） ---
    # 留空或占位值时配图功能自动关闭，行程生成按「无配图」降级
    UNSPLASH_ACCESS_KEY: str = ""
    PHOTO_CACHE_TTL_SECONDS: int = 86_400  # 检索结果缓存 24h，降低 API 配额消耗

    # --- LLM ---
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    LLM_API_KEY: str = "dev-llm-key"
    LLM_MODEL: str = "deepseek-chat"
    LLM_FALLBACK_MODEL: str | None = None

    # --- Rate limit ---
    MAX_GENERATE_PER_IP_DAY: int = 20
    MAX_CONCURRENT_GENERATE: int = 20
    # M4 限流（开发文档 11.1）：生成 5 次/10 分钟、查询 60 次/分钟、SSE 并发 ≤ 3/IP
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_GENERATE: int = 5
    RATE_LIMIT_GENERATE_WINDOW_SECONDS: int = 600
    RATE_LIMIT_QUERY_PER_MINUTE: int = 60
    MAX_SSE_PER_IP: int = 3
    # 连续 5xx 达到阈值时输出 ALERT 日志（M4 监控告警）
    ALERT_5XX_THRESHOLD: int = 5

    # --- Static map (M4 导出底图) ---
    AMAP_STATIC_MAP_URL: str = "https://restapi.amap.com/v3/staticmap"

    # --- 门票参考价（v2） ---
    TICKET_PRICE_PROVIDER: str = "fixture"  # fixture | ota（接真实 OTA 时新增实现类）
    TICKET_PRICE_TTL_SECONDS: int = 900  # 价格快照缓存 15 分钟


settings = Settings()
