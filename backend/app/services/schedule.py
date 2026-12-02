"""确定性排程器（M1 的「手工编排」）。

输入：需求画像 + 地图 Provider 返回的景点/餐饮/住宿候选
输出：逐日 ``DayPlan``（含时间窗、路线、费用）

**设计原则**
- 纯规则、可复现：不调用 LLM，也不依赖随机数。
- 时间不重叠：同一天内所有 item 按 ``start_time`` 单调递增，交通时间折算进
  下一项的到达时间（路线挂在下一项的 ``route_from_prev`` 上）。
- 候选不足时降级而不是报错：少排景点，但保证午/晚餐与住宿结构完整。
"""

from __future__ import annotations

import math
from datetime import date, time, timedelta
from decimal import Decimal

from app import schemas
from app.services.fixtures import haversine_m
from app.services.intent import RequirementProfile
from app.tools.map_provider import MapProvider, POIResult, RouteResult

# 时间窗（分钟，自 00:00 起算）
MORNING_START = 9 * 60            # 09:00
LUNCH_TIME = 12 * 60 + 30         # 12:30
LUNCH_MINUTES = 60
AFTERNOON_END = 18 * 60           # 18:00
DINNER_TIME = 18 * 60 + 30        # 18:30
DINNER_MINUTES = 90
HOTEL_TIME = 21 * 60              # 21:00
MAX_MEAL_DISTANCE_M = 10_000      # 餐厅距上一站超过该距离则跳过该餐（远郊日）

# 交通方式映射
_WALK_LIMIT_M = 1500              # mixed 模式下超过该距离改乘公交
_WALK_HARD_LIMIT_M = 3000         # 用户选「步行」但距离过远时兜底为公交


def _minutes_to_time(minutes: int) -> time:
    minutes = min(max(minutes, 0), 23 * 60 + 59)
    return time(hour=minutes // 60, minute=minutes % 60)


def _choose_mode(transport: str, straight_m: float) -> str:
    """把请求里的交通偏好折算成 Provider 支持的单一方式。"""
    if transport == "walk":
        return "walk" if straight_m <= _WALK_HARD_LIMIT_M else "transit"
    if transport in ("transit", "driving", "taxi"):
        return transport
    # mixed：近距离步行，远距离公交
    return "walk" if straight_m <= _WALK_LIMIT_M else "transit"


async def _route(
    provider: MapProvider,
    transport: str,
    prev: tuple[float, float],
    target: tuple[float, float],
) -> RouteResult:
    straight = haversine_m(prev[0], prev[1], target[0], target[1])
    mode = _choose_mode(transport, straight)
    return await provider.route(mode, prev[0], prev[1], target[0], target[1])


def _route_leg(result: RouteResult, mode: str) -> schemas.RouteLeg:
    return schemas.RouteLeg(
        mode=mode,  # type: ignore[arg-type]
        distance_m=result.distance_m,
        duration_min=result.duration_min,
        polyline=result.polyline,
    )


def poi_snapshot(result: POIResult) -> schemas.POI:
    """把 Provider 返回值转成接口快照。

    门票口径：``cost`` 为 ``None`` 表示上游缺失 → 置 0 且标记 ``unknown``，
    由预算评审 Agent 按类目基准价补全；``0`` 表示明确免费。
    """
    if result.type != "attraction" or result.cost is None:
        price, source = Decimal("0"), "unknown"
    else:
        price, source = Decimal(str(result.cost)), "poi"
    return schemas.POI(
        poi_id=result.poi_id,
        name=result.name,
        type=result.type,
        lng=result.lng,
        lat=result.lat,
        address=result.address,
        rating=result.rating,
        ticket_price=price,
        ticket_source=source,
        open_time=result.open_time,
    )


# 兼容旧调用点（M1 内部使用）
_to_poi = poi_snapshot


def _filter_foods(foods: list[POIResult], avoid_spicy: bool) -> list[POIResult]:
    if not avoid_spicy:
        return foods
    mild = [f for f in foods if not ("辣" in f.tags or "辣" in f.name)]
    return mild or foods


# 住宿档位 → 高德 typecode 中的中文关键词（fixture 用英文档位键，两种都匹配）
HOTEL_LEVEL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "hostel": ("旅馆招待所", "青年旅舍", "经济型"),
    "3star": ("三星级",),
    "4star": ("四星级",),
    "5star": ("五星级",),
}


def hotel_matches_level(hotel: POIResult, level: str) -> bool:
    """该住宿是否符合请求档位（兼容 fixture 的英文标签与高德的中文星级）。"""
    keywords = HOTEL_LEVEL_KEYWORDS.get(level, ())
    return level in hotel.tags or any(k in "".join(hotel.tags) for k in keywords)


def _pick_hotel(hotels: list[POIResult], level: str) -> POIResult | None:
    exact = [h for h in hotels if hotel_matches_level(h, level)]
    pool = exact or hotels
    if not pool:
        return None
    return sorted(pool, key=lambda h: (-(h.rating or 0), h.poi_id))[0]


def _order_attractions(
    attractions: list[POIResult],
    profile: RequirementProfile,
    anchor: tuple[float, float],
) -> list[POIResult]:
    """偏好加权排序 + 最近邻串链，让同一天的景点在地理上更紧凑。"""
    preferred = set(profile.preferred_tags)
    pool = sorted(
        attractions,
        key=lambda p: (-len(set(p.tags) & preferred), -(p.rating or 0), p.poi_id),
    )
    chain: list[POIResult] = []
    cursor = anchor
    while pool:
        # 只在排名前列的候选里做最近邻，避免为了顺路牺牲太多偏好匹配
        window = pool[:10]
        nearest = min(window, key=lambda p: haversine_m(cursor[0], cursor[1], p.lng, p.lat))
        chain.append(nearest)
        pool.remove(nearest)
        cursor = (nearest.lng, nearest.lat)
    return chain


def _split_days(
    chain: list[POIResult], day_count: int, per_day: int
) -> list[list[POIResult]]:
    """把串好的景点链切成逐日分组，尽量均分。"""
    total = min(len(chain), day_count * per_day)
    chain = chain[:total]
    if day_count <= 0:
        return []
    quotient, remainder = divmod(total, day_count)
    sizes = [quotient + 1] * remainder + [quotient] * (day_count - remainder)
    groups: list[list[POIResult]] = []
    cursor = 0
    for size in sizes:
        groups.append(chain[cursor : cursor + size])
        cursor += size
    return groups


def _pick_food(
    foods: list[POIResult],
    anchor: tuple[float, float],
    offset: int,
    exclude_poi_id: str | None = None,
) -> POIResult | None:
    if not foods:
        return None
    candidates = [f for f in foods if f.poi_id != exclude_poi_id]
    if not candidates:
        return None
    ordered = sorted(
        candidates, key=lambda f: haversine_m(anchor[0], anchor[1], f.lng, f.lat)
    )
    return ordered[offset % len(ordered)]


def _make_item(
    *,
    item_id: str,
    item_type: str,
    poi: POIResult | None,
    title: str,
    start_min: int,
    duration_min: int,
    cost: Decimal,
    note: str | None,
    route: schemas.RouteLeg | None,
) -> schemas.ItineraryItem:
    return schemas.ItineraryItem(
        item_id=item_id,
        type=item_type,  # type: ignore[arg-type]
        poi=_to_poi(poi) if poi else None,
        title=title,
        start_time=_minutes_to_time(start_min),
        end_time=_minutes_to_time(start_min + duration_min) if duration_min > 0 else None,
        duration_min=duration_min,
        cost=cost,
        note=note,
        route_from_prev=route,
    )


async def _add_place(
    *,
    provider: MapProvider,
    transport: str,
    prev: tuple[float, float],
    target: tuple[float, float],
    cursor: int,
    earliest_start: int,
) -> tuple[schemas.RouteLeg, int]:
    """计算「从 prev 到 target」的路线，返回路线与到达时间。"""
    result = await _route(provider, transport, prev, target)
    mode = _choose_mode(transport, haversine_m(prev[0], prev[1], target[0], target[1]))
    arrival = max(cursor + result.duration_min, earliest_start)
    return _route_leg(result, mode), arrival


async def build_days(
    profile: RequirementProfile,
    provider: MapProvider,
    *,
    city_lng: float,
    city_lat: float,
    attractions: list[POIResult],
    foods: list[POIResult],
    hotels: list[POIResult],
    attraction_groups: list[list[POIResult]] | None = None,
) -> list[schemas.DayPlan]:
    """生成逐日行程。

    ``attraction_groups`` 为 None 时使用「偏好排序 + 最近邻串链 + 均分」的
    M1 策略；传入时按调用方（PlannerAgent 的地理聚类）给定的分天结果排程。
    """
    request = profile.request
    day_count = profile.days
    hotel = _pick_hotel(hotels, request.hotel_level)
    food_pool = _filter_foods(foods, profile.avoid_spicy)
    base_xy = (hotel.lng, hotel.lat) if hotel else (city_lng, city_lat)

    if attraction_groups is None:
        ordered = _order_attractions(attractions, profile, base_xy)
        groups = _split_days(ordered, day_count, profile.attractions_per_day)
    else:
        groups = [_order_attractions(group, profile, base_xy) for group in attraction_groups]
        groups = (groups + [[] for _ in range(day_count)])[:day_count]

    plans: list[schemas.DayPlan] = []
    for day_index, group in enumerate(groups):
        day_date: date = request.start_date + timedelta(days=day_index)
        items: list[schemas.ItineraryItem] = []
        seq = 0
        cursor = MORNING_START
        prev = base_xy
        pending = list(group)
        morning_quota = math.ceil(len(group) / 2)

        # --- 上午：最多 half 个景点，必须在 12:30 前结束 ---
        placed_morning = 0
        while pending and placed_morning < morning_quota:
            poi = pending[0]
            route, arrival = await _add_place(
                provider=provider,
                transport=request.transport,
                prev=prev,
                target=(poi.lng, poi.lat),
                cursor=cursor,
                earliest_start=MORNING_START,
            )
            # 单点日（如远郊景区）允许跨过午餐时间，餐食顺延到游览结束后
            if arrival + profile.visit_minutes > LUNCH_TIME and len(group) > 1:
                break
            if arrival + profile.visit_minutes > AFTERNOON_END:
                break
            items.append(
                _make_item(
                    item_id=f"d{day_index}-{seq}",
                    item_type="attraction",
                    poi=poi,
                    title=poi.name,
                    start_min=arrival,
                    duration_min=profile.visit_minutes,
                    cost=Decimal(str(poi.cost or 0)),
                    note=f"建议游玩 {profile.visit_minutes} 分钟",
                    route=route,
                )
            )
            seq += 1
            placed_morning += 1
            cursor = arrival + profile.visit_minutes
            prev = (poi.lng, poi.lat)
            pending.pop(0)

        # --- 午餐：固定 12:30 之后，按实际到达顺延；远郊日无合适餐厅则跳过 ---
        lunch = _pick_food(food_pool, prev, day_index * 2)
        if lunch and haversine_m(prev[0], prev[1], lunch.lng, lunch.lat) > MAX_MEAL_DISTANCE_M:
            lunch = None
        if lunch:
            route, arrival = await _add_place(
                provider=provider,
                transport=request.transport,
                prev=prev,
                target=(lunch.lng, lunch.lat),
                cursor=cursor,
                earliest_start=LUNCH_TIME,
            )
            items.append(
                _make_item(
                    item_id=f"d{day_index}-{seq}",
                    item_type="food",
                    poi=lunch,
                    title=f"午餐 · {lunch.name}",
                    start_min=arrival,
                    duration_min=LUNCH_MINUTES,
                    cost=Decimal(str(lunch.cost or 0)),
                    note="人均参考价，未含酒水",
                    route=route,
                )
            )
            seq += 1
            cursor = arrival + LUNCH_MINUTES
            prev = (lunch.lng, lunch.lat)

        # --- 下午：排完剩余景点，18:00 前必须结束 ---
        while pending:
            poi = pending[0]
            route, arrival = await _add_place(
                provider=provider,
                transport=request.transport,
                prev=prev,
                target=(poi.lng, poi.lat),
                cursor=cursor,
                earliest_start=cursor,
            )
            if arrival + profile.visit_minutes > AFTERNOON_END:
                break
            items.append(
                _make_item(
                    item_id=f"d{day_index}-{seq}",
                    item_type="attraction",
                    poi=poi,
                    title=poi.name,
                    start_min=arrival,
                    duration_min=profile.visit_minutes,
                    cost=Decimal(str(poi.cost or 0)),
                    note=f"建议游玩 {profile.visit_minutes} 分钟",
                    route=route,
                )
            )
            seq += 1
            cursor = arrival + profile.visit_minutes
            prev = (poi.lng, poi.lat)
            pending.pop(0)

        # --- 晚餐：避开当天午餐，避免同一家餐厅吃两次 ---
        dinner = _pick_food(
            food_pool, prev, day_index * 2 + 1, exclude_poi_id=lunch.poi_id if lunch else None
        )
        if dinner:
            route, arrival = await _add_place(
                provider=provider,
                transport=request.transport,
                prev=prev,
                target=(dinner.lng, dinner.lat),
                cursor=cursor,
                earliest_start=DINNER_TIME,
            )
            items.append(
                _make_item(
                    item_id=f"d{day_index}-{seq}",
                    item_type="food",
                    poi=dinner,
                    title=f"晚餐 · {dinner.name}",
                    start_min=arrival,
                    duration_min=DINNER_MINUTES,
                    cost=Decimal(str(dinner.cost or 0)),
                    note="人均参考价，未含酒水",
                    route=route,
                )
            )
            seq += 1
            cursor = arrival + DINNER_MINUTES
            prev = (dinner.lng, dinner.lat)

        # --- 住宿：最后一晚不订房（当天返程） ---
        if hotel and day_index < day_count - 1:
            route, arrival = await _add_place(
                provider=provider,
                transport=request.transport,
                prev=prev,
                target=(hotel.lng, hotel.lat),
                cursor=cursor,
                earliest_start=HOTEL_TIME,
            )
            items.append(
                _make_item(
                    item_id=f"d{day_index}-{seq}",
                    item_type="hotel",
                    poi=hotel,
                    title=f"入住 · {hotel.name}",
                    start_min=arrival,
                    duration_min=0,
                    cost=Decimal(str(hotel.cost or 0)),
                    note="房费按档位基准价估算，未含实时房价",
                    route=route,
                )
            )

        attraction_count = sum(1 for i in items if i.type == "attraction")
        summary = f"游览 {attraction_count} 个景点"
        if hotel and day_index < day_count - 1:
            summary += f"，入住 {hotel.name}"
        elif hotel:
            summary += "，当天返程不订房"
        plans.append(
            schemas.DayPlan(
                date=day_date,
                day_index=day_index,
                items=items,
                summary=summary,
            )
        )

    return plans


async def build_days_from_groups(
    profile: RequirementProfile,
    provider: MapProvider,
    *,
    city_lng: float,
    city_lat: float,
    attraction_groups: list[list[POIResult]],
    foods: list[POIResult],
    hotels: list[POIResult],
) -> list[schemas.DayPlan]:
    """按调用方给定的分天景点簇排程（PlannerAgent 的 Plan-and-Solve 入口）。"""
    return await build_days(
        profile,
        provider,
        city_lng=city_lng,
        city_lat=city_lat,
        attractions=[],
        foods=foods,
        hotels=hotels,
        attraction_groups=attraction_groups,
    )
