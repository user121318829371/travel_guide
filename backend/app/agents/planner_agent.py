"""③ 行程编排 Agent（Plan-and-Solve）。

- **Plan**：把候选景点按经纬度做确定性 K-Means（k=天数），每个簇对应一天；
  抵达日/返程日景点减半，预留交通缓冲。
- **Solve**：按簇调用 ``ScheduleSolver``（``services.schedule``）完成块内排序、
  时间分配与路线，LLM 只负责天主题命名，不参与排程正确性。

``apply_fixes`` 负责执行评审 Agent 的结构化指令，保证「评审 → 修订」闭环。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from app import schemas
from app.agents.discovery_agent import CandidateSet
from app.agents.llm import LLMClient, NullLLM
from app.services import schedule as schedule_service
from app.services.intent import RequirementProfile
from app.tools.map_provider import MapProvider, POIResult

FixKind = Literal["replace_poi", "reduce_item", "swap_day"]


@dataclass(frozen=True)
class Fix:
    """评审 Agent 输出的结构化修订指令。"""

    kind: FixKind
    day_index: int
    item_id: str
    poi_id: str | None = None
    to_day_index: int | None = None


_THEME_SYSTEM_PROMPT = (
    "你是行程文案编辑。只输出 JSON："
    '{"themes": ["Day1 主题", "Day2 主题", ...]}，'
    "每个主题 2-6 个汉字，按天数顺序排列，禁止输出无关文本。"
)


def _point_distance(a: POIResult, b: POIResult) -> float:
    return (a.lng - b.lng) ** 2 + (a.lat - b.lat) ** 2


def _distance_to(lng: float, lat: float, poi: POIResult) -> float:
    return (poi.lng - lng) ** 2 + (poi.lat - lat) ** 2


def _cluster_attractions(
    attractions: list[POIResult],
    k: int,
    city_lng: float,
    city_lat: float,
) -> list[list[POIResult]]:
    """确定性 K-Means：最远点初始化 + 固定迭代，空簇从最大簇借点。"""
    if k <= 0:
        return []
    if not attractions:
        return [[] for _ in range(k)]

    day_count = k
    k = min(k, len(attractions))

    centroids: list[POIResult] = [
        max(attractions, key=lambda p: (_distance_to(city_lng, city_lat, p), p.poi_id))
    ]
    while len(centroids) < k:
        candidate = max(
            (p for p in attractions if p not in centroids),
            key=lambda p: (min(_point_distance(p, c) for c in centroids), p.poi_id),
        )
        centroids.append(candidate)

    groups: list[list[POIResult]] = [[] for _ in range(k)]
    for _ in range(20):
        groups = [[] for _ in range(k)]
        for poi in attractions:
            nearest = min(range(k), key=lambda i: (_point_distance(poi, centroids[i]), i))
            groups[nearest].append(poi)
        # 空簇修复：从最大簇转移离质心最远的点
        for empty in (i for i, group in enumerate(groups) if not group):
            donor = max(range(k), key=lambda i: len(groups[i]))
            if len(groups[donor]) <= 1:
                break
            farthest = max(groups[donor], key=lambda p: _point_distance(p, centroids[donor]))
            groups[donor].remove(farthest)
            groups[empty].append(farthest)
        new_centroids = list(centroids)
        for i, group in enumerate(groups):
            if not group:
                continue
            mean_lng = sum(p.lng for p in group) / len(group)
            mean_lat = sum(p.lat for p in group) / len(group)
            new_centroids[i] = min(
                group,
                key=lambda p: ((p.lng - mean_lng) ** 2 + (p.lat - mean_lat) ** 2, p.poi_id),
            )
        if all(
            _point_distance(a, b) < 1e-12
            for a, b in zip(centroids, new_centroids, strict=False)
        ):
            break
        centroids = new_centroids

    return (groups + [[] for _ in range(day_count - len(groups))])[:day_count]


def _theme(group: list[POIResult]) -> str:
    if not group:
        return "自由活动"
    counts = Counter(tag for poi in group for tag in poi.tags)
    top = [tag for tag, _ in counts.most_common(2)]
    return "·".join(top) if top else "城市漫步"


class PlannerAgent:
    def __init__(self, provider: MapProvider, llm: LLMClient | None = None) -> None:
        self._provider = provider
        self._llm = llm or NullLLM()

    # ------------------------------------------------------------------ run
    async def run(
        self,
        candidates: CandidateSet,
        profile: RequirementProfile,
    ) -> list[schemas.DayPlan]:
        groups = _cluster_attractions(
            candidates.attractions, profile.days, candidates.city_lng, candidates.city_lat
        )
        groups = self._balance(groups, profile.attractions_per_day)
        groups = self._trim_edges(groups)

        days = await schedule_service.build_days_from_groups(
            profile,
            self._provider,
            city_lng=candidates.city_lng,
            city_lat=candidates.city_lat,
            attraction_groups=groups,
            foods=candidates.foods,
            hotels=candidates.hotels,
        )
        await self._decorate(days, groups)
        return days

    # ------------------------------------------------------------------ plan
    @staticmethod
    def _balance(groups: list[list[POIResult]], per_day: int) -> list[list[POIResult]]:
        """每簇最多保留 ``per_day`` 个景点（多出的仍留在候选集供替换）。"""
        balanced: list[list[POIResult]] = []
        for group in groups:
            ordered = sorted(group, key=lambda p: (-(p.rating or 0), p.poi_id))
            balanced.append(ordered[:per_day])
        return balanced

    @staticmethod
    def _trim_edges(groups: list[list[POIResult]]) -> list[list[POIResult]]:
        """抵达日/返程日景点减半（至少保留 1 个），天数 ≤2 时不处理。"""
        if len(groups) < 3:
            return groups
        trimmed = [list(group) for group in groups]
        for edge in (0, len(trimmed) - 1):
            group = trimmed[edge]
            if len(group) <= 1:
                continue
            keep = max(1, math.ceil(len(group) / 2))
            trimmed[edge] = group[:keep]
        return trimmed

    async def _decorate(self, days: list[schemas.DayPlan], groups: list[list[POIResult]]) -> None:
        themes = [_theme(group) for group in groups]
        if self._llm.available and days:
            data = await self._llm.complete_json(
                _THEME_SYSTEM_PROMPT,
                "\n".join(
                    f"Day{index + 1}: "
                    + "、".join(poi.name for poi in group)
                    + f"（关键词：{_theme(group)}）"
                    for index, group in enumerate(groups)
                ),
                temperature=0.6,
            )
            raw = (data or {}).get("themes")
            if isinstance(raw, list) and len(raw) == len(days):
                themes = [
                    text.strip() if isinstance(text, str) and 2 <= len(text.strip()) <= 8 else themes[i]
                    for i, text in enumerate(raw)
                ]
        for day, theme in zip(days, themes, strict=False):
            day.summary = f"{theme}｜{day.summary}" if day.summary else theme

    # ------------------------------------------------------------------ fix
    def apply_fixes(
        self,
        days: list[schemas.DayPlan],
        fixes: list[Fix],
        candidates: CandidateSet,
        profile: RequirementProfile,
    ) -> list[schemas.DayPlan]:
        """执行评审指令，返回修订后的逐日计划（原地修改并返回同一列表）。"""
        for fix in fixes:
            if not 0 <= fix.day_index < len(days):
                continue
            day = days[fix.day_index]
            item = next((i for i in day.items if i.item_id == fix.item_id), None)
            if item is None:
                continue
            if fix.kind == "reduce_item":
                day.items.remove(item)
            elif fix.kind == "replace_poi" and fix.poi_id:
                poi = candidates.find(fix.poi_id)
                if poi is not None and poi.type == "attraction":
                    self._replace_attraction(item, poi, profile)
            elif (
                fix.kind == "swap_day"
                and fix.to_day_index is not None
                and 0 <= fix.to_day_index < len(days)
            ):
                self._swap_with_day(days[fix.to_day_index], item)
        return days

    @staticmethod
    def _replace_attraction(
        item: schemas.ItineraryItem, poi: POIResult, profile: RequirementProfile
    ) -> None:
        item.poi = schedule_service.poi_snapshot(poi)
        item.title = poi.name
        item.cost = item.poi.ticket_price if item.poi else item.cost
        if item.poi and item.poi.ticket_source == "unknown":
            item.note = "建议游玩；门票未取到公开价，待评审补全"
        else:
            item.note = f"建议游玩 {profile.visit_minutes} 分钟"

    @staticmethod
    def _swap_with_day(target_day: schemas.DayPlan, item: schemas.ItineraryItem) -> None:
        counterpart = next(
            (i for i in target_day.items if i.type == "attraction" and i.poi), None
        )
        if counterpart is None:
            return
        item.poi, counterpart.poi = counterpart.poi, item.poi
        item.title, counterpart.title = counterpart.title, item.title
        item.cost, counterpart.cost = counterpart.cost, item.cost
        item.note, counterpart.note = counterpart.note, item.note
