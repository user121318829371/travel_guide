"""POI 搜索代理与前端配置（开发文档 4.2 / 8.1）。

- ``GET /pois/search``：给「添加景点」抽屉用，经 ``MapProvider`` 统一出口；
- ``GET /config``：下发非敏感配置，前端据此决定是否启用 AMap JSAPI。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app import schemas
from app.api.deps import enforce_query_limit, get_provider
from app.core.config import settings
from app.services.fixtures import supported_cities
from app.services.schedule import poi_snapshot
from app.tools.map_provider import MapProvider, UnsupportedDestinationError

router = APIRouter(tags=["catalog"])


@router.get(
    "/pois/search",
    response_model=schemas.PoiSearchResponse,
    summary="POI 搜索代理",
    dependencies=[Depends(enforce_query_limit)],
)
async def search_pois(
    city: str = Query(min_length=1, max_length=50, description="目的地城市"),
    keywords: str = Query(default="", max_length=100, description="关键字，留空返回热门候选"),
    types: str = Query(default="attraction,food", description="attraction,food,hotel 逗号分隔"),
    page_size: int = Query(default=20, ge=1, le=50),
    provider: MapProvider = Depends(get_provider),
) -> schemas.PoiSearchResponse:
    try:
        results = await provider.poi_search(keywords, city, types, page_size)
    except UnsupportedDestinationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    items = [poi_snapshot(result) for result in results]
    return schemas.PoiSearchResponse(items=items, total=len(items))


@router.get("/config", response_model=schemas.ConfigResponse, summary="前端运行时配置")
async def get_config() -> schemas.ConfigResponse:
    return schemas.ConfigResponse(
        map_provider=settings.MAP_PROVIDER,
        coordinate_system="GCJ02",
        supported_cities=supported_cities(),
        amap_js_key=settings.AMAP_JS_KEY,
        amap_security_code=settings.AMAP_SECURITY_CODE,
        editing_enabled=True,
        max_day_items=12,
        route_buffer_min=10,
    )
