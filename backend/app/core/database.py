"""SQLAlchemy 异步引擎与会话工厂。

M1 使用 SQLite（``sqlite+aiosqlite``）单表存 JSON 快照，生产切 Postgres 只改
``DATABASE_URL``。测试通过 ``configure()`` 指向临时文件，避免污染 dev.db。

SQLite 使用 ``NullPool``：每个请求新建连接，既避免跨事件循环复用连接，
也规避 aiosqlite 在 TestClient / pytest 多 loop 场景下的 "attached to a
different loop" 问题。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from app.core.config import settings


class Base(DeclarativeBase):
    pass


class ItineraryRecord(Base):
    """行程快照表。

    v1 直接存完整 ``Itinerary`` JSON，避免过早拆分 days/items 多表。
    M5 起补充归属与收藏列（ADR-001）：``device_id`` 为免登录归属标识，
    ``user_id`` 预留账号体系迁移目标，均不进 JSON 快照。
    """

    __tablename__ = "itineraries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    favorite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ShareRecord(Base):
    """只读分享快照（开发文档 10.2）。

    分享物冻结当时的 ``Itinerary`` 全量 JSON，之后编辑行程不会改变已发出的链接。
    """

    __tablename__ = "shares"

    share_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    itinerary_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class CollabInviteRecord(Base):
    """协作邀请链接（v2 多人协作）。

    每个行程同一时刻只有一条有效邀请（``itinerary_id`` 唯一），
    重复创建幂等返回同一 token，与分享快照的确定性策略一致。
    """

    __tablename__ = "collab_invites"

    token: Mapped[str] = mapped_column(String(32), primary_key=True)
    itinerary_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class CollaboratorRecord(Base):
    """协作者成员表：加入邀请后可编辑对应行程。"""

    __tablename__ = "collaborators"

    itinerary_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="editor")
    joined_at: Mapped[str] = mapped_column(String(40), nullable=False)


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_database_url: str | None = None


def configure(database_url: str | None = None) -> None:
    """切换数据库地址（主要供测试使用）。调用前应确保旧引擎已 dispose。"""
    global _database_url, _engine, _session_factory
    _database_url = database_url
    _engine = None
    _session_factory = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        url = _database_url or settings.DATABASE_URL
        kwargs: dict[str, object] = {"echo": settings.DATABASE_ECHO}
        if url.startswith("sqlite"):
            kwargs["poolclass"] = NullPool
        _engine = create_async_engine(url, **kwargs)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory


_M5_ITINERARY_COLUMNS: dict[str, str] = {
    "device_id": "VARCHAR(64)",
    "user_id": "VARCHAR(32)",
    "favorite": "BOOLEAN NOT NULL DEFAULT 0",
}


async def init_db() -> None:
    """建表并做轻量列迁移（M1 用 create_all；生产迁移切 Alembic）。

    dev 环境已有 ``itineraries`` 表时，``create_all`` 不会补新列，
    这里对 M5 新增的归属/收藏列做幂等 ``ALTER TABLE ADD COLUMN``。
    """
    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if get_engine().url.get_backend_name() == "sqlite":
            await _ensure_itinerary_columns(conn)


async def _ensure_itinerary_columns(conn) -> None:  # noqa: ANN001 — SyncConnection
    def _missing(sync_conn) -> list[str]:  # noqa: ANN001
        rows = sync_conn.exec_driver_sql("PRAGMA table_info(itineraries)").fetchall()
        existing = {row[1] for row in rows}
        return [name for name in _M5_ITINERARY_COLUMNS if name not in existing]

    def _apply(sync_conn) -> None:  # noqa: ANN001
        for name in _missing(sync_conn):
            sync_conn.exec_driver_sql(
                f"ALTER TABLE itineraries ADD COLUMN {name} {_M5_ITINERARY_COLUMNS[name]}"
            )

    await conn.run_sync(_apply)


async def dispose_db() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        yield session
