"""多人协作仓储（v2）：邀请链接 + 协作者成员表。

与分享快照共用「确定性幂等」思路：同一行程重复创建邀请返回同一 token；
加入协作幂等（已加入则直接返回）。只处理持久化，权限判定在 API 层组装。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import database
from app.core.database import CollabInviteRecord, CollaboratorRecord


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CollabRepository:
    """协作邀请与成员的读写入口。可注入 session_factory 便于测试。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
        self._session_factory = session_factory

    def _factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory or database.get_session_factory()

    # --------------------------------------------------------------- invites
    async def create_or_get_invite(
        self, itinerary_id: str, created_by: str | None
    ) -> CollabInviteRecord:
        """每个行程只有一条有效邀请，重复创建返回既有 token。"""
        async with self._factory()() as session:
            existing = (
                await session.execute(
                    select(CollabInviteRecord).where(
                        CollabInviteRecord.itinerary_id == itinerary_id
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing

            record = CollabInviteRecord(
                token=f"civ_{secrets.token_urlsafe(9)}",
                itinerary_id=itinerary_id,
                created_by=created_by,
                created_at=_now(),
            )
            session.add(record)
            await session.commit()
            return record

    async def get_invite(self, token: str) -> CollabInviteRecord | None:
        async with self._factory()() as session:
            return await session.get(CollabInviteRecord, token)

    # ----------------------------------------------------------- collaborators
    async def add_collaborator(self, itinerary_id: str, device_id: str) -> bool:
        """加入协作，幂等。返回是否为本次新加入。"""
        async with self._factory()() as session:
            existing = await session.get(CollaboratorRecord, (itinerary_id, device_id))
            if existing is not None:
                return False
            session.add(
                CollaboratorRecord(
                    itinerary_id=itinerary_id,
                    device_id=device_id,
                    role="editor",
                    joined_at=_now(),
                )
            )
            await session.commit()
            return True

    async def remove_collaborator(self, itinerary_id: str, device_id: str) -> bool:
        """退出协作，幂等。返回是否确有删除。"""
        async with self._factory()() as session:
            existing = await session.get(CollaboratorRecord, (itinerary_id, device_id))
            if existing is None:
                return False
            await session.delete(existing)
            await session.commit()
            return True

    async def is_collaborator(self, itinerary_id: str, device_id: str) -> bool:
        async with self._factory()() as session:
            return (
                await session.get(CollaboratorRecord, (itinerary_id, device_id))
            ) is not None

    async def list_collaborators(self, itinerary_id: str) -> list[CollaboratorRecord]:
        async with self._factory()() as session:
            rows = (
                await session.execute(
                    select(CollaboratorRecord)
                    .where(CollaboratorRecord.itinerary_id == itinerary_id)
                    .order_by(CollaboratorRecord.joined_at)
                )
            ).scalars().all()
            return list(rows)

    async def list_itinerary_ids_for(self, device_id: str) -> list[str]:
        """该设备作为协作者加入的行程 id 列表（历史列表合并用）。"""
        async with self._factory()() as session:
            rows = (
                await session.execute(
                    select(CollaboratorRecord.itinerary_id).where(
                        CollaboratorRecord.device_id == device_id
                    )
                )
            ).all()
            return [row[0] for row in rows]
