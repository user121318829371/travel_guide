"""路由依赖注入。

Provider 由配置决定（dev 默认 fixture，生产切 amap），业务层只拿到 ``MapProvider``；
任务注册表挂在 ``app.state`` 上，随应用 lifespan 创建与关闭。
"""

from __future__ import annotations

import logging
from functools import lru_cache

from fastapi import HTTPException, Request

from app.agents.llm import LLMClient, build_llm
from app.core.config import settings
from app.core.ratelimit import ConcurrentConnectionGate, SlidingWindowLimiter
from app.repositories.collab_repo import CollabRepository
from app.repositories.itinerary_repo import ItineraryRepository
from app.repositories.share_repo import ShareRepository
from app.services.fixtures import FixtureMapProvider
from app.services.photos import PhotoService
from app.services.ticket_price import FixtureTicketPriceProvider, TicketPriceService
from app.tools.map_provider import MapProvider
from app.workers.tasks import TaskRegistry

logger = logging.getLogger(__name__)


# 进程内限流器（M4）。测试可 ``reset()`` 后调整 limit 复现 429。
generate_limiter = SlidingWindowLimiter(
    settings.RATE_LIMIT_GENERATE, settings.RATE_LIMIT_GENERATE_WINDOW_SECONDS
)
query_limiter = SlidingWindowLimiter(settings.RATE_LIMIT_QUERY_PER_MINUTE, 60)
sse_gate = ConcurrentConnectionGate(settings.MAX_SSE_PER_IP)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def device_id_header(request: Request) -> str | None:
    """免登录归属标识（ADR-001）：前端在 localStorage 生成 UUID，随 X-Device-Id 头发送。"""
    device_id = request.headers.get("x-device-id")
    if not device_id:
        return None
    device_id = device_id.strip()
    return device_id if 0 < len(device_id) <= 64 else None


def _enforce(limiter: SlidingWindowLimiter, request: Request, message: str) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    allowed, _remaining, retry_after = limiter.allow(client_ip(request))
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=message,
            headers={"Retry-After": str(retry_after), "X-RateLimit-Remaining": "0"},
        )


def enforce_generate_limit(request: Request) -> None:
    _enforce(generate_limiter, request, "生成请求过于频繁，请稍后再试")


def enforce_query_limit(request: Request) -> None:
    _enforce(query_limiter, request, "查询请求过于频繁，请稍后再试")


@lru_cache(maxsize=1)
def get_llm() -> LLMClient:
    """按配置构建 LLM 客户端；占位 Key 时返回 NullLLM（走确定性实现）。"""
    return build_llm()


@lru_cache(maxsize=1)
def get_provider() -> MapProvider:
    if settings.MAP_PROVIDER == "fixture" or not settings.AMAP_WEB_KEY.strip():
        if settings.MAP_PROVIDER != "fixture":
            logger.warning("AMAP_WEB_KEY 未配置，地图能力回退到 fixture")
        return FixtureMapProvider()
    # 延迟导入：业务层不直接依赖具体 Provider 实现（ADR-004）
    from app.tools.amap import AmapProvider

    return AmapProvider(settings.AMAP_WEB_KEY)


def get_repository() -> ItineraryRepository:
    return ItineraryRepository()


@lru_cache(maxsize=1)
def get_photo_service() -> PhotoService:
    """景点配图服务（v2）：无有效 Unsplash Key 时自动关闭，不阻断生成。"""
    from app.tools.unsplash import UnsplashProvider

    provider = UnsplashProvider(
        settings.UNSPLASH_ACCESS_KEY, ttl_seconds=settings.PHOTO_CACHE_TTL_SECONDS
    )
    return PhotoService(provider)


def get_share_repository() -> ShareRepository:
    return ShareRepository()


def get_collab_repository() -> CollabRepository:
    return CollabRepository()


@lru_cache(maxsize=1)
def get_ticket_price_service() -> TicketPriceService:
    """门票参考价服务（v2）：进程内 15 分钟缓存，Provider 按配置选择。"""
    if settings.TICKET_PRICE_PROVIDER == "fixture":
        return TicketPriceService(FixtureTicketPriceProvider())
    raise ValueError(f"未知门票价格 Provider: {settings.TICKET_PRICE_PROVIDER}")


def get_registry(request: Request) -> TaskRegistry:
    return request.app.state.registry
