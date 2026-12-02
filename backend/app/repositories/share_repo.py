"""只读分享快照仓储（开发文档 10.2）。

分享链接按 ``itinerary_id + version`` 生成确定性 ID：同一版本重复分享返回同一链接，
编辑后生成新版本则得到新链接，旧链接保持冻结。
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import schemas
from app.core import database
from app.core.database import ShareRecord


class ShareRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
        self._session_factory = session_factory

    def _factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory or database.get_session_factory()

    async def create_or_get(self, itinerary: schemas.Itinerary) -> ShareRecord:
        share_id = f"shr_{sha256(f'{itinerary.id}:{itinerary.version}'.encode()).hexdigest()[:12]}"
        async with self._factory()() as session:
            record = await session.get(ShareRecord, share_id)
            if record is not None:
                return record

            record = ShareRecord(
                share_id=share_id,
                itinerary_id=itinerary.id,
                version=itinerary.version,
                payload=itinerary.model_dump_json(),
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
            await session.merge(record)
            await session.commit()
            return record

    async def get(self, share_id: str) -> schemas.Itinerary | None:
        async with self._factory()() as session:
            record = await session.get(ShareRecord, share_id)
        if record is None:
            return None
        return schemas.Itinerary.model_validate_json(record.payload)
