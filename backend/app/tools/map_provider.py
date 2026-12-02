"""地图能力的**供应商级抽象**（ADR-004）。

业务层统一依赖 ``MapProvider`` ABC，v1 只落地 ``AmapProvider``。
接入 Google Maps / Mapbox 时只需新增实现类，不动上层业务代码。

**严格约束**：业务代码（``services/``、``agents/``）禁止直接 import
``tools/amap.py`` 中的具体实现，必须通过依赖注入拿到 ``MapProvider`` 实例。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal


CoordinateSystem = Literal["GCJ02", "WGS84", "BD09"]


class UnsupportedDestinationError(ValueError):
    """目的地不在当前 Provider 支持范围内（ADR-004 地理围栏）。"""


@dataclass(frozen=True)
class POIResult:
    poi_id: str
    name: str
    type: str
    lng: float
    lat: float
    rating: float | None = None
    cost: float | None = None
    address: str | None = None
    # 以下为可选元数据：高德实现可从 typecode / biz_ext 填充，
    # Fixture 实现用于携带排程所需的开放时间、游玩时长与标签。
    tags: tuple[str, ...] = ()
    open_time: str | None = None
    duration_min: int | None = None


@dataclass(frozen=True)
class RouteResult:
    distance_m: int
    duration_min: int
    polyline: list[tuple[float, float]]


class MapProvider(ABC):
    """地图供应商统一接口。

    ``coordinate_system`` 属性标识该 Provider 返回的坐标系，供业务层做坐标转换判断。
    """

    coordinate_system: CoordinateSystem

    @abstractmethod
    async def geocode(self, city: str) -> tuple[float, float, str]:
        """城市名 → (lng, lat, adcode)。"""

    @abstractmethod
    async def poi_search(
        self, keywords: str, city: str, types: str, page_size: int = 20
    ) -> list[POIResult]:
        """关键字检索。"""

    @abstractmethod
    async def poi_around(
        self, lng: float, lat: float, radius_m: int, keywords: str = ""
    ) -> list[POIResult]:
        """周边检索。"""

    @abstractmethod
    async def poi_detail(self, poi_id: str, city: str) -> POIResult | None:
        """按 ``poi_id`` 回查 POI（行程编辑「添加/替换」使用）。

        返回 None 表示该 POI 不存在或不属于当前城市。
        """

    @abstractmethod
    async def route(
        self,
        mode: str,
        from_lng: float,
        from_lat: float,
        to_lng: float,
        to_lat: float,
    ) -> RouteResult:
        """路径规划。mode ∈ {walk, driving, transit}"""

    @abstractmethod
    async def static_map_bytes(
        self,
        width: int,
        height: int,
        markers: list[tuple[float, float, str]],
        polylines: list[list[tuple[float, float]]],
    ) -> bytes:
        """静态地图 PNG 字节流。用于前端导出稿的地图底图（ADR-002）。"""

    @abstractmethod
    def is_destination_supported(self, lng: float, lat: float) -> bool:
        """地理围栏：判断坐标是否落在该 Provider 支持范围内。

        高德实现用中国国界线 geojson 做 ``point_in_polygon``，境外坐标返回 False。
        """
