"""接口契约的唯一来源。

与开发文档 4.4 节对齐，字段变更在此模块修改后，
``scripts/export_openapi.py`` 会重新生成 openapi.json，前端类型随之更新。

**约定**：本模块只放 Pydantic 模型，不含任何业务逻辑、ORM 或网络调用。
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Pace = Literal["relaxed", "normal", "intense"]
BudgetLevel = Literal["economy", "comfort", "luxury"]
TransportMode = Literal["walk", "transit", "driving", "taxi", "mixed"]
ItemType = Literal["attraction", "food", "hotel", "transit"]
HotelLevel = Literal["hostel", "3star", "4star", "5star"]
CoordinateSystem = Literal["GCJ02", "WGS84", "BD09"]
CollabRole = Literal["owner", "editor"]


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class TravelRequest(BaseModel):
    """行程生成请求。"""

    destination: str = Field(min_length=1, max_length=50, description="目的地城市（中文，如'成都'）")
    start_date: date
    end_date: date
    travelers: int = Field(default=2, ge=1, le=20)
    budget_level: BudgetLevel = "comfort"
    total_budget: Decimal | None = Field(default=None, ge=0, description="人均预算（元），留空则按档位估算")
    preferences: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="兴趣标签，从 [自然风光/人文历史/美食/亲子/夜生活/购物/摄影/博物馆/户外运动] 中选",
    )
    pace: Pace = "normal"
    transport: TransportMode = "mixed"
    hotel_level: HotelLevel = "3star"
    dietary: list[str] = Field(default_factory=list, description="忌口或饮食偏好，如 ['不吃辣']")
    include_intercity: bool = Field(default=False, description="是否估算往返大交通")

    @model_validator(mode="after")
    def _check_range(self) -> "TravelRequest":
        days = (self.end_date - self.start_date).days + 1
        if days < 1:
            raise ValueError("结束日期不能早于开始日期")
        if days > 15:
            raise ValueError("单次行程最长支持 15 天")
        return self


# ---------------------------------------------------------------------------
# POI / Route
# ---------------------------------------------------------------------------


class POI(BaseModel):
    """高德 POI 检索结果（快照）。"""

    poi_id: str
    name: str
    type: str = Field(description="高德 typecode 归类：attraction / food / hotel")
    lng: float
    lat: float = Field(description="坐标系由 Provider.coordinate_system 决定，v1 为 GCJ-02")
    address: str | None = None
    rating: float | None = None
    ticket_price: Decimal = Decimal("0")
    ticket_source: Literal["poi", "estimated", "unknown"] = "unknown"
    open_time: str | None = Field(default=None, description="示例：'08:00-18:00'")
    photo_url: str | None = None
    photo_credit: str | None = Field(
        default=None, description="Unsplash 署名文案（展示用，如 'Photo by X on Unsplash'）"
    )
    photo_credit_link: str | None = Field(
        default=None, description="Unsplash 作品落地页（含 utm 参数，署名链接必须可点击）"
    )


class RouteLeg(BaseModel):
    """两个相邻点位之间的路径。"""

    mode: TransportMode
    distance_m: int
    duration_min: int
    polyline: list[tuple[float, float]] = Field(description="[(lng, lat), ...]，坐标系同 POI")


# ---------------------------------------------------------------------------
# Itinerary
# ---------------------------------------------------------------------------


class ItineraryItem(BaseModel):
    item_id: str
    type: ItemType
    poi: POI | None = None
    title: str
    start_time: time | None = None
    end_time: time | None = None
    duration_min: int = 0
    cost: Decimal = Decimal("0")
    note: str | None = None
    route_from_prev: RouteLeg | None = None


class DayPlan(BaseModel):
    date: date
    day_index: int
    items: list[ItineraryItem]
    summary: str | None = None


class BudgetBreakdown(BaseModel):
    tickets: Decimal
    hotels: Decimal
    food: Decimal
    local_transport: Decimal
    intercity_transport: Decimal = Decimal("0")
    total: Decimal
    per_person: Decimal
    currency: str = "CNY"
    assumptions: list[str] = Field(
        default_factory=list,
        description="预算假设说明，如 ['酒店按 4 星 420 元/晚估算，未含实时房价']",
    )


class Itinerary(BaseModel):
    """完整行程（API 响应 / DB 快照）。"""

    id: str
    version: int = 1
    provider: str = Field(default="amap", description="MapProvider 实现名（预留 Google/Mapbox）")
    coordinate_system: CoordinateSystem = "GCJ02"
    request: TravelRequest
    title: str
    days: list[DayPlan]
    budget: BudgetBreakdown
    tips: list[str] = Field(default_factory=list)
    degrade_reason: str | None = Field(default=None, description="若非正常生成，标注降级原因")
    favorite: bool = Field(default=False, description="是否收藏（M5，收藏列为准，快照镜像）")
    created_at: str


# ---------------------------------------------------------------------------
# Async task / SSE
# ---------------------------------------------------------------------------


class TaskAccepted(BaseModel):
    task_id: str
    itinerary_id: str
    stream_url: str


class SSEEvent(BaseModel):
    event: Literal["stage", "partial", "done", "error", "ping"]
    data: dict


# ---------------------------------------------------------------------------
# Edit / PATCH
# ---------------------------------------------------------------------------


class _EditOpBase(BaseModel):
    op: str


class AddOp(_EditOpBase):
    op: Literal["add"] = "add"
    day_index: int
    after_index: int
    poi_id: str


class RemoveOp(_EditOpBase):
    op: Literal["remove"] = "remove"
    day_index: int
    item_id: str


class MoveOp(_EditOpBase):
    op: Literal["move"] = "move"
    item_id: str
    to_day_index: int
    to_index: int


class ItineraryItemPatch(BaseModel):
    """Update 操作的可编辑字段（未传字段保持不变）。"""

    start_time: str | None = Field(default=None, description="HH:MM")
    duration_min: int | None = Field(default=None, ge=0, le=600)
    title: str | None = None
    note: str | None = None
    poi_id: str | None = Field(default=None, description="传入则替换该行程项的 POI")


class UpdateOp(_EditOpBase):
    op: Literal["update"] = "update"
    item_id: str
    patch: ItineraryItemPatch


EditOperation = AddOp | RemoveOp | MoveOp | UpdateOp


class ItineraryPatch(BaseModel):
    version: int
    operations: list[EditOperation]


class RecalculateRequest(BaseModel):
    """重算请求：留空表示全量重算。"""

    version: int | None = Field(default=None, description="传入时做乐观锁校验")
    day_indexes: list[int] | None = Field(default=None, description="为空表示全部天数")


# ---------------------------------------------------------------------------
# POI 搜索 / 前端配置
# ---------------------------------------------------------------------------


class PoiSearchResponse(BaseModel):
    items: list[POI]
    total: int


class ConfigResponse(BaseModel):
    """下发给前端的非敏感配置。

    ``amap_js_key`` 为空时前端自动降级为内置 SVG 地图（离线开发）。
    JS Key 本身必然暴露在浏览器，生产环境需配合高德控制台域名白名单。
    """

    map_provider: str
    coordinate_system: CoordinateSystem = "GCJ02"
    supported_cities: list[str]
    amap_js_key: str = ""
    amap_security_code: str = ""
    editing_enabled: bool = True
    max_day_items: int = 12
    route_buffer_min: int = 10


class ShareResponse(BaseModel):
    """只读分享短链（开发文档 10.2）。"""

    share_id: str
    share_url: str = Field(description="前端只读路由，形如 /s/{share_id}")
    itinerary_id: str
    version: int
    read_only: bool = True
    created_at: str


# ---------------------------------------------------------------------------
# 归属 / 历史 / 收藏 / 账号迁移（M5，ADR-001）
# ---------------------------------------------------------------------------


class ItinerarySummary(BaseModel):
    """历史行程列表条目（不含完整日程，避免一次性下发大 JSON）。"""

    id: str
    title: str
    destination: str
    start_date: date
    end_date: date
    days: int
    version: int
    favorite: bool
    created_at: str
    role: CollabRole = "owner"


class FavoriteRequest(BaseModel):
    favorite: bool


class ClaimRequest(BaseModel):
    """账号迁移：登录后把 device_id 名下行程迁移到 user_id（开发文档 ADR-001）。"""

    device_id: str = Field(min_length=1, max_length=64)
    user_id: str = Field(min_length=1, max_length=32)


class ClaimResponse(BaseModel):
    migrated: int = Field(description="迁移的行程数量")


# ---------------------------------------------------------------------------
# 多人协作（v2：邀请链接式，基于 device_id + version 乐观锁）
# ---------------------------------------------------------------------------


class CollabInviteResponse(BaseModel):
    """协作邀请链接。同一行程幂等：重复创建返回同一 token。"""

    token: str
    invite_url: str = Field(description="前端加入协作路由，形如 /collab/{token}")
    itinerary_id: str
    created_at: str


class CollabInviteInfo(BaseModel):
    """邀请链接的公开预览（加入页展示，不含完整行程）。"""

    itinerary_id: str
    title: str
    destination: str
    start_date: date
    end_date: date
    days: int
    member_count: int = Field(description="当前协作者数量（不含所有者）")


class CollabJoinResponse(BaseModel):
    itinerary_id: str
    title: str
    role: CollabRole = Field(description="所有者加入自己行程时为 owner，否则为 editor")


class CollaboratorEntry(BaseModel):
    device_id: str
    role: CollabRole
    joined_at: str | None = Field(description="所有者无加入时间，为 None")


class CollaboratorListResponse(BaseModel):
    itinerary_id: str
    members: list[CollaboratorEntry]


# ---------------------------------------------------------------------------
# 门票参考价（v2：快照 + 官方跳转，绝不承诺实付价）
# ---------------------------------------------------------------------------


class TicketPriceSnapshot(BaseModel):
    """单个收费景点的门票参考价快照。

    合规口径（开发文档 v2 排期）：只展示「参考价 + 快照时间 + 跳转官方页」，
    不承诺实付价格；缓存 15 分钟内有效。
    """

    item_id: str = Field(description="行程项 ID")
    poi_id: str
    title: str
    reference_price: Decimal = Field(description="单人参考价（元）")
    currency: str = "CNY"
    fetched_at: str = Field(description="价格快照时间（ISO8601）")
    source: str = Field(description="价格来源标识，如 fixture-ota")
    booking_url: str = Field(description="官方预订跳转链接")
    fresh: bool = Field(description="本次是否实时拉取（False 表示命中缓存）")


class TicketPriceResponse(BaseModel):
    items: list[TicketPriceSnapshot]
    cache_ttl_seconds: int
    disclaimer: str = Field(description="合规免责声明，前端必须展示")


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "down"]
    version: str
    checks: dict[str, str]
