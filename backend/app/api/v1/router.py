"""API v1 总路由器。

M4 已接入静态地图代理、只读分享与 Prometheus 指标；
M5 实现免登录归属（X-Device-Id）、历史行程、收藏与 /auth/claim 迁移。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from app import schemas
from app.api.deps import get_repository
from app.api.v1 import catalog, collab, itineraries, shares
from app.core.config import settings
from app.core.metrics import metrics
from app.repositories.itinerary_repo import ItineraryRepository

router = APIRouter(prefix="/api/v1", tags=["v1"])
router.include_router(itineraries.router)
router.include_router(catalog.router)
router.include_router(shares.router)
router.include_router(collab.router)


@router.get("/healthz", response_model=schemas.HealthResponse, tags=["meta"])
async def healthz() -> schemas.HealthResponse:
    """健康检查。"""
    return schemas.HealthResponse(
        status="ok",
        version=settings.APP_VERSION,
        checks={
            "db": "skip",
            "redis": "skip",
            "amap_quota": "skip",
        },
    )


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics() -> Response:
    """Prometheus 文本格式指标（开发文档 11.2）。"""
    return Response(
        content=metrics.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.post(
    "/auth/claim",
    response_model=schemas.ClaimResponse,
    summary="账号迁移：device_id 名下行程迁移到 user_id（ADR-001）",
)
async def claim_itineraries(
    payload: schemas.ClaimRequest,
    repository: ItineraryRepository = Depends(get_repository),
) -> schemas.ClaimResponse:
    migrated = await repository.claim(payload.device_id, payload.user_id)
    return schemas.ClaimResponse(migrated=migrated)
