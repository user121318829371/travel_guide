"""行程生成、查询与编辑路由。

- ``POST /itineraries``：202 + task_id，生成在后台任务里跑
- ``GET /itineraries/{task_id}/stream``：SSE，先回放已产出的阶段事件，再推实时事件
- ``GET /itineraries/{id}``：读取已落库的完整行程
- ``PATCH /itineraries/{id}``：应用编辑操作，返回全新版本（version 乐观锁）
- ``POST /itineraries/{id}/recalculate``：重算指定/全部日期的路线与预算
"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from app import schemas
from app.api.deps import (
    client_ip,
    device_id_header,
    enforce_generate_limit,
    enforce_query_limit,
    get_collab_repository,
    get_provider,
    get_registry,
    get_repository,
    get_ticket_price_service,
    sse_gate,
)
from app.api.v1.collab import require_edit_permission
from app.core.metrics import metrics
from app.repositories.collab_repo import CollabRepository
from app.repositories.itinerary_repo import ItineraryRepository
from app.services import itinerary_edit, static_map
from app.services.ticket_price import TicketPriceService
from app.tools.map_provider import MapProvider
from app.workers.tasks import TaskRegistry

router = APIRouter(tags=["itineraries"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",  # 关闭 Nginx 缓冲，保证逐事件下发
}

PING_INTERVAL_SECONDS = 15


def _format_sse(event: schemas.SSEEvent) -> str:
    data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event.event}\ndata: {data}\n\n"


@router.post(
    "/itineraries",
    response_model=schemas.TaskAccepted,
    status_code=202,
    summary="创建行程生成任务",
    dependencies=[Depends(enforce_generate_limit)],
)
async def create_itinerary(
    payload: schemas.TravelRequest,
    registry: TaskRegistry = Depends(get_registry),
    device_id: str | None = Depends(device_id_header),
) -> schemas.TaskAccepted:
    return registry.create(payload, device_id=device_id)


@router.get(
    "/itineraries/{task_id}/stream",
    summary="订阅生成进度（SSE）",
    response_class=StreamingResponse,
)
async def stream_itinerary(
    task_id: str,
    request: Request,
    registry: TaskRegistry = Depends(get_registry),
) -> StreamingResponse:
    if registry.get(task_id) is None:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")

    ip = client_ip(request)
    if not sse_gate.acquire(ip):
        raise HTTPException(
            status_code=429,
            detail=f"同时进行的进度订阅超过 {sse_gate.max_per_key} 个，请稍后再试",
            headers={"Retry-After": "5"},
        )
    metrics.gauge_inc("sse_connections_active")
    released = False

    def release() -> None:
        nonlocal released
        if released:
            return
        released = True
        sse_gate.release(ip)
        metrics.gauge_dec("sse_connections_active")

    async def event_source():
        agen = registry.stream(task_id)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(agen.__anext__(), timeout=PING_INTERVAL_SECONDS)
                except TimeoutError:
                    payload = json.dumps({"ts": int(time.time())}, ensure_ascii=False)
                    yield f"event: ping\ndata: {payload}\n\n"
                    continue
                except StopAsyncIteration:
                    break
                yield _format_sse(event)
        finally:
            await agen.aclose()
            release()

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream; charset=utf-8",
        headers=_SSE_HEADERS,
    )


@router.get(
    "/itineraries",
    response_model=list[schemas.ItinerarySummary],
    summary="按归属列出历史行程（M5，X-Device-Id）",
    dependencies=[Depends(enforce_query_limit)],
)
async def list_itineraries(
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
) -> list[schemas.ItinerarySummary]:
    if device_id is None:
        # 免登录场景：没有归属标识就意味着没有「我的行程」
        return []
    return await repository.list_by_device(device_id)


@router.get(
    "/itineraries/{itinerary_id}",
    response_model=schemas.Itinerary,
    summary="获取行程",
    dependencies=[Depends(enforce_query_limit)],
)
async def get_itinerary(
    itinerary_id: str,
    repository: ItineraryRepository = Depends(get_repository),
) -> schemas.Itinerary:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    return itinerary


@router.get(
    "/itineraries/{itinerary_id}/static-map",
    summary="导出用静态地图（PNG 代理 / SVG 兜底）",
)
async def get_static_map(
    itinerary_id: str,
    width: int = Query(default=750, ge=200, le=1200, alias="w"),
    height: int = Query(default=420, ge=200, le=900, alias="h"),
    day_index: int | None = Query(default=None, ge=0, le=20),
    repository: ItineraryRepository = Depends(get_repository),
) -> Response:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")

    png = await static_map.fetch_amap_png(itinerary, width, height, day_index)
    if png is not None:
        return Response(
            content=png,
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=300"},
        )

    svg = static_map.render_svg(itinerary, width, height, day_index)
    return Response(
        content=svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.patch(
    "/itineraries/{itinerary_id}",
    response_model=schemas.Itinerary,
    summary="应用行程编辑（增/删/移/改）",
)
async def patch_itinerary(
    itinerary_id: str,
    payload: schemas.ItineraryPatch,
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
    provider: MapProvider = Depends(get_provider),
    collab: CollabRepository = Depends(get_collab_repository),
) -> schemas.Itinerary:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    await require_edit_permission(itinerary_id, device_id, repository, collab)
    if payload.version != itinerary.version:
        raise HTTPException(
            status_code=409,
            detail=f"版本冲突：当前版本 {itinerary.version}，请求版本 {payload.version}",
        )

    try:
        next_version = await itinerary_edit.apply_operations(
            itinerary, payload.operations, provider
        )
    except itinerary_edit.EditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await repository.save(next_version)
    return next_version


@router.post(
    "/itineraries/{itinerary_id}/recalculate",
    response_model=schemas.Itinerary,
    summary="重算路线与预算（可选日期范围）",
)
async def recalculate_itinerary(
    itinerary_id: str,
    payload: schemas.RecalculateRequest | None = None,
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
    provider: MapProvider = Depends(get_provider),
    collab: CollabRepository = Depends(get_collab_repository),
) -> schemas.Itinerary:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    await require_edit_permission(itinerary_id, device_id, repository, collab)

    body = payload or schemas.RecalculateRequest()
    if body.version is not None and body.version != itinerary.version:
        raise HTTPException(
            status_code=409,
            detail=f"版本冲突：当前版本 {itinerary.version}，请求版本 {body.version}",
        )

    try:
        next_version = await itinerary_edit.recalculate(
            itinerary, provider, body.day_indexes
        )
    except itinerary_edit.EditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await repository.save(next_version)
    return next_version


@router.get(
    "/itineraries/{itinerary_id}/ticket-prices",
    response_model=schemas.TicketPriceResponse,
    summary="门票参考价快照（v2：15 分钟缓存，refresh=true 强制刷新）",
    dependencies=[Depends(enforce_query_limit)],
)
async def get_ticket_prices(
    itinerary_id: str,
    refresh: bool = Query(default=False),
    repository: ItineraryRepository = Depends(get_repository),
    service: TicketPriceService = Depends(get_ticket_price_service),
) -> schemas.TicketPriceResponse:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    return await service.get_prices(itinerary, refresh=refresh)


@router.patch(
    "/itineraries/{itinerary_id}/favorite",
    response_model=schemas.Itinerary,
    summary="切换收藏状态（M5，不改变内容版本）",
)
async def set_favorite(
    itinerary_id: str,
    payload: schemas.FavoriteRequest,
    repository: ItineraryRepository = Depends(get_repository),
) -> schemas.Itinerary:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    await repository.set_favorite(itinerary_id, payload.favorite)
    itinerary.favorite = payload.favorite
    return itinerary
