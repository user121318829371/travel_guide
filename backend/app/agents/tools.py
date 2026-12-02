"""Agent 工具层：把 ``MapProvider`` 的原子能力包成 ReAct 可调用的工具。

与 ``services/`` 一样只依赖 ``MapProvider`` 抽象（ADR-004），
不 import 任何具体供应商实现，也不做业务决策。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.tools.map_provider import MapProvider, POIResult, RouteResult


@dataclass(frozen=True)
class ReActStep:
    """一条 ``Thought → Action → Observation`` 记录。"""

    thought: str
    action: str
    action_input: dict[str, Any]
    observation: dict[str, Any]


@dataclass
class ToolBox:
    provider: MapProvider
    calls: list[str] = field(default_factory=list)

    async def poi_search(
        self,
        keywords: str,
        city: str,
        types: str,
        page_size: int = 30,
    ) -> list[POIResult]:
        page_size = max(1, min(page_size, 30))
        results = await self.provider.poi_search(keywords, city, types, page_size)
        self.calls.append("poi_search")
        return results

    async def poi_around(
        self,
        lng: float,
        lat: float,
        radius_m: int,
        keywords: str = "",
    ) -> list[POIResult]:
        radius_m = max(500, min(radius_m, 30_000))
        results = await self.provider.poi_around(lng, lat, radius_m, keywords)
        self.calls.append("poi_around")
        return results

    async def route(
        self,
        mode: str,
        from_lng: float,
        from_lat: float,
        to_lng: float,
        to_lat: float,
    ) -> RouteResult:
        result = await self.provider.route(mode, from_lng, from_lat, to_lng, to_lat)
        self.calls.append("route")
        return result

    @staticmethod
    def describe() -> list[dict[str, str]]:
        """工具清单（供 Prompt 与调试面板展示）。"""
        return [
            {
                "name": "poi_search",
                "args": "keywords, city, types, page_size",
                "desc": "按关键词与类目检索 POI（types ∈ attraction/food/hotel）",
            },
            {
                "name": "poi_around",
                "args": "lng, lat, radius_m, keywords",
                "desc": "以某点为圆心做周边检索，用于「离酒店近的餐厅」",
            },
            {
                "name": "route",
                "args": "mode, from_lng, from_lat, to_lng, to_lat",
                "desc": "路径规划，返回距离、耗时与折线",
            },
        ]

    @staticmethod
    def observation(pois: list[POIResult] | None = None, **extra: Any) -> dict[str, Any]:
        """把工具结果压缩成可写入 trace 的短字典。"""
        payload: dict[str, Any] = {}
        if pois is not None:
            payload["count"] = len(pois)
            payload["poi_ids"] = [poi.poi_id for poi in pois[:10]]
        payload.update(extra)
        return payload
