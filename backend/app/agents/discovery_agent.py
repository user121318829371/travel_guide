"""② POI 检索 Agent（ReAct）。

循环 ``Thought → Action(tool) → Observation``，硬上限 8 步，禁止死循环。
检索策略（文档 5.3）：
1. 城市全量 + 兴趣标签多轮检索，按 ``poi_id`` 去重；
2. 剔除评分 < 3.5、距城市中心 > 80km 的点；
3. 每类保底：景点 ``days*3``（上限 30）、餐饮 ``days*4``、酒店 5；
4. 门票缺失保留 ``cost=None``，交给预算评审 Agent 按类目基准价补全。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.tools import ReActStep, ToolBox
from app.services.fixtures import haversine_m
from app.services.intent import RequirementProfile
from app.services.schedule import hotel_matches_level
from app.tools.map_provider import MapProvider, POIResult

MAX_REACT_STEPS = 8
MIN_RATING = 3.5
MAX_RADIUS_M = 80_000
ATTRACTION_CAP = 30
HOTEL_CAP = 5
AROUND_RADIUS_M = 5_000


@dataclass
class CandidateSet:
    """DiscoveryAgent 的产出：只允许后续 Planner 从这里选点（抑制幻觉）。"""

    attractions: list[POIResult]
    foods: list[POIResult]
    hotels: list[POIResult]
    city_lng: float
    city_lat: float
    city_adcode: str
    trace: list[ReActStep] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def poi_ids(self) -> set[str]:
        return {poi.poi_id for poi in (*self.attractions, *self.foods, *self.hotels)}

    def find(self, poi_id: str) -> POIResult | None:
        for poi in (*self.attractions, *self.foods, *self.hotels):
            if poi.poi_id == poi_id:
                return poi
        return None


def _distance_from_center(poi: POIResult, lng: float, lat: float) -> float:
    return haversine_m(lng, lat, poi.lng, poi.lat)


class DiscoveryAgent:
    def __init__(self, provider: MapProvider, max_steps: int = MAX_REACT_STEPS) -> None:
        self._provider = provider
        self._tools = ToolBox(provider)
        self._max_steps = max(1, min(max_steps, MAX_REACT_STEPS))

    # ------------------------------------------------------------------ plan
    @staticmethod
    def _plan(profile: RequirementProfile) -> list[tuple[str, dict[str, Any], str]]:
        destination = profile.request.destination
        plan: list[tuple[str, dict[str, Any], str]] = [
            (
                "poi_search",
                {
                    "keywords": "",
                    "city": destination,
                    "types": "attraction",
                    "page_size": ATTRACTION_CAP,
                },
                "先拉取目的地全量景点，建立候选池",
            )
        ]
        for tag in profile.preferred_tags[:3]:
            if tag not in ("自然风光", "人文历史", "美食"):
                continue
            plan.append(
                (
                    "poi_search",
                    {
                        "keywords": tag,
                        "city": destination,
                        "types": "attraction",
                        "page_size": ATTRACTION_CAP,
                    },
                    f"按偏好「{tag}」补检景点，提升匹配度",
                )
            )
        plan.append(
            (
                "poi_search",
                {
                    "keywords": "",
                    "city": destination,
                    "types": "food",
                    "page_size": ATTRACTION_CAP,
                },
                "检索当地餐饮候选，准备午/晚餐",
            )
        )
        plan.append(
            (
                "poi_search",
                {
                    "keywords": "",
                    "city": destination,
                    "types": "hotel",
                    "page_size": HOTEL_CAP,
                },
                "检索住宿候选，保证每晚不换酒店",
            )
        )
        return plan

    # ------------------------------------------------------------------ run
    async def run(self, profile: RequirementProfile) -> CandidateSet:
        request = profile.request
        city_lng, city_lat, adcode = await self._provider.geocode(request.destination)

        raw_attractions: dict[str, POIResult] = {}
        raw_foods: dict[str, POIResult] = {}
        raw_hotels: dict[str, POIResult] = {}
        trace: list[ReActStep] = []
        notes: list[str] = []

        async def run_search(
            action_input: dict[str, Any], thought: str, step_no: int
        ) -> list[POIResult]:
            results = await self._tools.poi_search(**action_input)
            types = action_input["types"]
            accepted = self._ingest(results, types, raw_attractions, raw_foods, raw_hotels,
                                    city_lng, city_lat, profile)
            trace.append(
                ReActStep(
                    thought=f"[{step_no}] {thought}",
                    action="poi_search",
                    action_input=action_input,
                    observation=ToolBox.observation(results, accepted=accepted),
                )
            )
            return results

        steps_used = 0
        for step_no, (_action, action_input, thought) in enumerate(self._plan(profile), start=1):
            if steps_used >= self._max_steps:
                break
            await run_search(action_input, thought, step_no)
            steps_used += 1

        # 酒店确定后，用周边检索补充「离酒店近」的餐厅
        hotel = self._match_hotel(raw_hotels, request.hotel_level)
        food_target = max(profile.days * 4, 4)
        if hotel and len(raw_foods) < food_target and steps_used < self._max_steps:
            around_input = {
                "lng": hotel.lng,
                "lat": hotel.lat,
                "radius_m": AROUND_RADIUS_M,
                "keywords": "美食",
            }
            results = await self._tools.poi_around(**around_input)
            accepted = self._ingest(results, "food", raw_attractions, raw_foods, raw_hotels,
                                    city_lng, city_lat, profile)
            steps_used += 1
            trace.append(
                ReActStep(
                    thought=f"[{steps_used}] 酒店已定，检索周边餐厅减少通勤",
                    action="poi_around",
                    action_input=around_input,
                    observation=ToolBox.observation(results, accepted=accepted),
                )
            )

        attractions = self._rank_attractions(list(raw_attractions.values()), profile)
        foods = sorted(raw_foods.values(), key=lambda p: (-(p.rating or 0), p.poi_id))
        hotels = sorted(raw_hotels.values(), key=lambda p: (-(p.rating or 0), p.poi_id))[:HOTEL_CAP]

        quota_attraction = profile.days * 3
        if len(attractions) < quota_attraction:
            notes.append(
                f"景点候选 {len(attractions)} 个，低于保底 {quota_attraction} 个，将按实际数量排程"
            )
        if len(foods) < food_target:
            notes.append(f"餐饮候选 {len(foods)} 个，低于保底 {food_target} 个")
        if len(hotels) < HOTEL_CAP:
            notes.append(f"住宿候选 {len(hotels)} 个，低于保底 {HOTEL_CAP} 个")

        return CandidateSet(
            attractions=attractions,
            foods=foods,
            hotels=hotels,
            city_lng=city_lng,
            city_lat=city_lat,
            city_adcode=adcode,
            trace=trace,
            notes=notes,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _ingest(
        results: list[POIResult],
        types: str,
        attractions: dict[str, POIResult],
        foods: dict[str, POIResult],
        hotels: dict[str, POIResult],
        city_lng: float,
        city_lat: float,
        profile: RequirementProfile,
    ) -> int:
        """过滤 + 去重 + 归类，返回本次新增且通过过滤的数量。"""
        type_set = {part.strip() for part in types.split(",") if part.strip()}
        pool = (
            attractions
            if type_set == {"attraction"}
            else foods
            if type_set == {"food"}
            else hotels
        )
        added = 0
        for poi in results:
            if poi.type not in type_set:
                continue
            if poi.rating is not None and poi.rating < MIN_RATING:
                continue
            if _distance_from_center(poi, city_lng, city_lat) > MAX_RADIUS_M:
                continue
            if (
                profile.avoid_spicy
                and poi.type == "food"
                and ("辣" in poi.tags or "辣" in poi.name or "火锅" in poi.name)
            ):
                continue
            if poi.poi_id in pool:
                continue
            pool[poi.poi_id] = poi
            added += 1
        return added

    @staticmethod
    def _rank_attractions(
        attractions: list[POIResult], profile: RequirementProfile
    ) -> list[POIResult]:
        preferred = set(profile.preferred_tags)
        quota = min(
            ATTRACTION_CAP,
            max(profile.days * 3, profile.days * profile.attractions_per_day + 3),
        )

        def score(poi: POIResult) -> tuple[int, float, str]:
            match = len(set(poi.tags) & preferred)
            return (-match, -(poi.rating or 0), poi.poi_id)

        return sorted(attractions, key=score)[:quota]

    @staticmethod
    def _match_hotel(hotels: dict[str, POIResult], level: str) -> POIResult | None:
        if not hotels:
            return None
        exact = [h for h in hotels.values() if hotel_matches_level(h, level)]
        pool = exact or list(hotels.values())
        return sorted(pool, key=lambda h: (-(h.rating or 0), h.poi_id))[0]
