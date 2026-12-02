"""多人协作路由（v2）。

- ``POST /itineraries/{id}/collab-invite``：所有者创建协作邀请链接（幂等）
- ``GET /collab/{token}``：邀请公开预览（加入页展示）
- ``POST /collab/{token}/join``：加入协作（需 ``X-Device-Id``，幂等）
- ``GET /itineraries/{id}/collaborators``：成员列表（所有者/协作者可见）
- ``DELETE /itineraries/{id}/collaborators/me``：退出协作

权限模型：行程有归属（``device_id``）时，编辑类接口仅所有者/协作者可用；
匿名行程（无归属）保持 v1 行为——知道 id 即可编辑。
只读分享（``/s/{share_id}``）与可写协作链接是两条独立链路。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import schemas
from app.api.deps import (
    device_id_header,
    enforce_query_limit,
    get_collab_repository,
    get_repository,
)
from app.repositories.collab_repo import CollabRepository
from app.repositories.itinerary_repo import ItineraryRepository

router = APIRouter(tags=["collab"])


async def require_edit_permission(
    itinerary_id: str,
    device_id: str | None,
    repository: ItineraryRepository,
    collab: CollabRepository,
) -> None:
    """编辑权限：所有者 / 已加入协作者放行；匿名行程不限制（v1 兼容）。"""
    owner = await repository.get_owner_id(itinerary_id)
    if owner is None:
        return
    if device_id is not None and device_id == owner:
        return
    if device_id is not None and await collab.is_collaborator(itinerary_id, device_id):
        return
    raise HTTPException(
        status_code=403, detail="没有编辑权限：仅行程所有者与协作者可编辑"
    )


@router.post(
    "/itineraries/{itinerary_id}/collab-invite",
    response_model=schemas.CollabInviteResponse,
    summary="创建协作邀请链接（所有者，幂等）",
)
async def create_collab_invite(
    itinerary_id: str,
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
    collab: CollabRepository = Depends(get_collab_repository),
) -> schemas.CollabInviteResponse:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")

    owner = await repository.get_owner_id(itinerary_id)
    if owner is not None and device_id != owner:
        raise HTTPException(status_code=403, detail="只有行程所有者可以创建协作邀请")

    record = await collab.create_or_get_invite(itinerary_id, created_by=device_id)
    return schemas.CollabInviteResponse(
        token=record.token,
        invite_url=f"/collab/{record.token}",
        itinerary_id=itinerary_id,
        created_at=record.created_at,
    )


@router.get(
    "/collab/{token}",
    response_model=schemas.CollabInviteInfo,
    summary="协作邀请公开预览",
    dependencies=[Depends(enforce_query_limit)],
)
async def get_collab_invite(
    token: str,
    repository: ItineraryRepository = Depends(get_repository),
    collab: CollabRepository = Depends(get_collab_repository),
) -> schemas.CollabInviteInfo:
    invite = await collab.get_invite(token)
    if invite is None:
        raise HTTPException(status_code=404, detail="协作邀请不存在或已失效")
    itinerary = await repository.get(invite.itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在或已删除")

    members = await collab.list_collaborators(itinerary.id)
    return schemas.CollabInviteInfo(
        itinerary_id=itinerary.id,
        title=itinerary.title,
        destination=itinerary.request.destination,
        start_date=itinerary.request.start_date,
        end_date=itinerary.request.end_date,
        days=len(itinerary.days),
        member_count=len(members),
    )


@router.post(
    "/collab/{token}/join",
    response_model=schemas.CollabJoinResponse,
    summary="加入协作（幂等；所有者加入自己行程返回 owner）",
)
async def join_collab(
    token: str,
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
    collab: CollabRepository = Depends(get_collab_repository),
) -> schemas.CollabJoinResponse:
    if device_id is None:
        raise HTTPException(status_code=400, detail="缺少 X-Device-Id 头，无法加入协作")

    invite = await collab.get_invite(token)
    if invite is None:
        raise HTTPException(status_code=404, detail="协作邀请不存在或已失效")
    itinerary = await repository.get(invite.itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在或已删除")

    owner = await repository.get_owner_id(itinerary.id)
    role: schemas.CollabRole = "editor"
    if owner is not None and device_id == owner:
        role = "owner"
    else:
        await collab.add_collaborator(itinerary.id, device_id)

    return schemas.CollabJoinResponse(
        itinerary_id=itinerary.id, title=itinerary.title, role=role
    )


@router.get(
    "/itineraries/{itinerary_id}/collaborators",
    response_model=schemas.CollaboratorListResponse,
    summary="协作者列表（所有者/协作者可见）",
    dependencies=[Depends(enforce_query_limit)],
)
async def list_collaborators(
    itinerary_id: str,
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
    collab: CollabRepository = Depends(get_collab_repository),
) -> schemas.CollaboratorListResponse:
    itinerary = await repository.get(itinerary_id)
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在")

    owner = await repository.get_owner_id(itinerary_id)
    if owner is None:
        # 匿名行程没有协作成员概念
        return schemas.CollaboratorListResponse(itinerary_id=itinerary_id, members=[])
    is_member = device_id == owner or (
        device_id is not None and await collab.is_collaborator(itinerary_id, device_id)
    )
    if not is_member:
        raise HTTPException(status_code=403, detail="仅行程所有者与协作者可查看成员列表")

    members = [schemas.CollaboratorEntry(device_id=owner, role="owner", joined_at=None)]
    members += [
        schemas.CollaboratorEntry(
            device_id=record.device_id, role="editor", joined_at=record.joined_at
        )
        for record in await collab.list_collaborators(itinerary_id)
    ]
    return schemas.CollaboratorListResponse(itinerary_id=itinerary_id, members=members)


@router.delete(
    "/itineraries/{itinerary_id}/collaborators/me",
    summary="退出协作（所有者不可退出）",
)
async def leave_collab(
    itinerary_id: str,
    device_id: str | None = Depends(device_id_header),
    repository: ItineraryRepository = Depends(get_repository),
    collab: CollabRepository = Depends(get_collab_repository),
) -> dict[str, bool]:
    if device_id is None:
        raise HTTPException(status_code=400, detail="缺少 X-Device-Id 头")
    owner = await repository.get_owner_id(itinerary_id)
    if owner is not None and device_id == owner:
        raise HTTPException(status_code=400, detail="行程所有者不能退出协作")
    removed = await collab.remove_collaborator(itinerary_id, device_id)
    return {"removed": removed}
