"""只读分享短链路由（开发文档 10.2 / 11）。

- ``POST /itineraries/{id}/share``：按当前版本生成确定性快照链接，重复调用幂等；
- ``GET /shares/{share_id}``：读取冻结快照，不暴露任何编辑接口。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import schemas
from app.api.deps import enforce_query_limit, get_repository, get_share_repository
from app.repositories.itinerary_repo import ItineraryRepository
from app.repositories.share_repo import ShareRepository

router = APIRouter(tags=["shares"])


@router.post(
    "/itineraries/{itinerary_id}/share",
    response_model=schemas.ShareResponse,
    summary="创建只读分享链接（同一版本幂等）",
)
async def create_share(
    itinerary_id: str,
    repository: ItineraryRepository = Depends(get_repository),
    shares: ShareRepository = Depends(get_share_repository),
) -> schemas.ShareResponse:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")

    record = await shares.create_or_get(itinerary)
    return schemas.ShareResponse(
        share_id=record.share_id,
        share_url=f"/s/{record.share_id}",
        itinerary_id=record.itinerary_id,
        version=record.version,
        read_only=True,
        created_at=record.created_at,
    )


@router.get(
    "/shares/{share_id}",
    response_model=schemas.Itinerary,
    summary="读取分享快照（只读）",
    dependencies=[Depends(enforce_query_limit)],
)
async def get_share(
    share_id: str,
    shares: ShareRepository = Depends(get_share_repository),
) -> schemas.Itinerary:
    itinerary = await shares.get(share_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    return itinerary
