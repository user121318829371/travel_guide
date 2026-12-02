"""行程仓储：单表 JSON 快照读写 + 归属/收藏列（M5）。

只处理持久化，不承载业务规则；``services/`` 不直接碰 ORM Session。

归属字段（``device_id`` / ``user_id``）只存在于表列，不进 ``payload`` JSON，
因此分享快照不会泄露归属信息；``favorite`` 同时写入列与快照，
列用于列表过滤/排序，快照用于 GET 响应。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import schemas
from app.core import database
from app.core.database import CollaboratorRecord, ItineraryRecord


class ItineraryRepository:
    """行程读写入口。可注入 session_factory 便于测试。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
        self._session_factory = session_factory

    def _factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory or database.get_session_factory()

    # ------------------------------------------------------------------ write
    async def save(
        self, itinerary: schemas.Itinerary, device_id: str | None = None
    ) -> None:
        """保存快照；已存在记录时保留原归属，``device_id`` 仅对新建生效。"""
        async with self._factory()() as session:
            existing = await session.get(ItineraryRecord, itinerary.id)
            record = ItineraryRecord(
                id=itinerary.id,
                payload=itinerary.model_dump_json(),
                created_at=itinerary.created_at,
                favorite=itinerary.favorite,
                device_id=existing.device_id if existing else device_id,
                user_id=existing.user_id if existing else None,
            )
            await session.merge(record)
            await session.commit()

    async def set_favorite(self, itinerary_id: str, favorite: bool) -> None:
        """同步收藏列与快照中的 favorite 镜像，不改变行程内容版本。"""
        async with self._factory()() as session:
            record = await session.get(ItineraryRecord, itinerary_id)
            if record is None:
                return
            record.favorite = favorite
            itinerary = schemas.Itinerary.model_validate_json(record.payload)
            itinerary.favorite = favorite
            record.payload = itinerary.model_dump_json()
            await session.commit()

    async def claim(self, device_id: str, user_id: str) -> int:
        """把 device_id 名下行程迁移到 user_id（登录后调用，ADR-001）。"""
        async with self._factory()() as session:
            rows = (
                await session.execute(
                    select(ItineraryRecord).where(ItineraryRecord.device_id == device_id)
                )
            ).scalars().all()
            for record in rows:
                record.device_id = None
                record.user_id = user_id
            await session.commit()
            return len(rows)

    # ------------------------------------------------------------------- read
    async def get(self, itinerary_id: str) -> schemas.Itinerary | None:
        async with self._factory()() as session:
            record = await session.get(ItineraryRecord, itinerary_id)
        if record is None:
            return None
        itinerary = schemas.Itinerary.model_validate_json(record.payload)
        itinerary.favorite = record.favorite
        return itinerary

    async def get_owner_id(self, itinerary_id: str) -> str | None:
        """返回所有者的 device_id；记录不存在或为匿名行程时返回 None。"""
        async with self._factory()() as session:
            record = await session.get(ItineraryRecord, itinerary_id)
        return record.device_id if record is not None else None

    async def list_by_device(
        self, device_id: str, limit: int = 50
    ) -> list[schemas.ItinerarySummary]:
        """按归属列出历史行程摘要，最新的在前。

        v2 起合并「我创建的」（role=owner）与「我协作的」（role=editor）。
        """
        async with self._factory()() as session:
            owned = (
                await session.execute(
                    select(ItineraryRecord)
                    .where(ItineraryRecord.device_id == device_id)
                    .order_by(ItineraryRecord.created_at.desc())
                    .limit(limit)
                )
            ).scalars().all()

            collab_ids = (
                await session.execute(
                    select(CollaboratorRecord.itinerary_id).where(
                        CollaboratorRecord.device_id == device_id
                    )
                )
            ).all()
            owned_ids = {record.id for record in owned}
            collab_records = (
                await session.execute(
                    select(ItineraryRecord).where(
                        ItineraryRecord.id.in_(
                            [row[0] for row in collab_ids if row[0] not in owned_ids]
                        )
                    )
                )
            ).scalars().all() if collab_ids else []

        def _summary(record: ItineraryRecord, role: schemas.CollabRole) -> schemas.ItinerarySummary:
            itinerary = schemas.Itinerary.model_validate_json(record.payload)
            return schemas.ItinerarySummary(
                id=itinerary.id,
                title=itinerary.title,
                destination=itinerary.request.destination,
                start_date=itinerary.request.start_date,
                end_date=itinerary.request.end_date,
                days=len(itinerary.days),
                version=itinerary.version,
                favorite=record.favorite,
                created_at=record.created_at,
                role=role,
            )

        summaries = [_summary(record, "owner") for record in owned]
        summaries += [_summary(record, "editor") for record in collab_records]
        summaries.sort(key=lambda item: item.created_at, reverse=True)
        return summaries[:limit]
