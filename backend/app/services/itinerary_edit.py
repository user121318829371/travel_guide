"""行程编辑与增量重算（开发文档 4.3 PATCH / 6.5 编辑交互）。

职责：
- 应用 ``add / remove / move / update`` 编辑操作；
- 只重算**受影响日期**的路线、到达与离开时间（未受影响的天原样保留）；
- 预算依赖全量天数，每次编辑后整体重算；
- ``version`` 由调用方做乐观锁校验，本模块负责 +1。

**为什么返回全量行程**：前端整树替换可以避免增量同步导致的状态漂移
（开发文档 4.3），服务端是唯一事实源。

时间轴口径与 6.5 对齐：``next_start = prev_end + route_duration + buffer(10min)``，
超过 23:00 时在当天摘要里标注「当天过满」。
"""

from __future__ import annotations

from datetime import time
from decimal import Decimal
from typing import Any
from uuid import uuid4

from app import schemas
from app.services.budget import compute_budget
from app.services.fixtures import haversine_m
from app.services.schedule import _choose_mode, _minutes_to_time
from app.tools.map_provider import MapProvider, POIResult

# 重算参数（与开发文档 6.5 的时间轴算法一致）
DAY_START_MIN = 9 * 60
ROUTE_BUFFER_MIN = 10
LUNCH_FLOOR_MIN = 12 * 60
DINNER_FLOOR_MIN = 18 * 60 + 30
HOTEL_FLOOR_MIN = 21 * 60
DAY_OVERFLOW_MIN = 23 * 60

_DEFAULT_DURATION: dict[str, int] = {
    "attraction": 90,
    "food": 60,
    "hotel": 0,
    "transit": 0,
}

_UPDATE_ALLOWED_KEYS = {"start_time", "duration_min", "note", "title", "poi_id"}


class EditError(ValueError):
    """可映射为 HTTP 400 的编辑错误（参数越界、item 不存在等）。"""


def _validate_day(days: list[schemas.DayPlan], day_index: int) -> schemas.DayPlan:
    if day_index < 0 or day_index >= len(days):
        raise EditError(f"day_index 越界：{day_index}，当前共 {len(days)} 天")
    return days[day_index]


def _find_item(
    days: list[schemas.DayPlan], item_id: str
) -> tuple[int, int]:
    for day_index, day in enumerate(days):
        for item_index, item in enumerate(day.items):
            if item.item_id == item_id:
                return day_index, item_index
    raise EditError(f"行程项不存在：{item_id}")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(value, high))


async def _load_poi(
    provider: MapProvider, poi_id: str, destination: str
) -> POIResult:
    poi = await provider.poi_detail(poi_id, destination)
    if poi is None:
        raise EditError(f"POI 不存在或不属于「{destination}」：{poi_id}")
    return poi


def _price_of(result: POIResult) -> Decimal:
    """编辑新增项的金额口径。

    景点：门票价；餐饮：人均；酒店：房费/晚。缺失时置 0，
    由预算口径统一按类目基准价兜底。
    """
    if result.cost is None:
        return Decimal("0")
    return Decimal(str(result.cost))


def _build_item(result: POIResult) -> schemas.ItineraryItem:
    item_type = result.type if result.type in _DEFAULT_DURATION else "attraction"
    if item_type == "food":
        title = f"餐食 · {result.name}"
        note = "人均参考价，未含酒水"
    elif item_type == "hotel":
        title = f"入住 · {result.name}"
        note = "房费按档位基准价估算，未含实时房价"
    else:
        title = result.name
        note = f"建议游玩 {result.duration_min or _DEFAULT_DURATION['attraction']} 分钟"

    return schemas.ItineraryItem(
        item_id=f"itm_{uuid4().hex[:12]}",
        type=item_type,  # type: ignore[arg-type]
        poi=_poi_snapshot(result),
        title=title,
        duration_min=result.duration_min or _DEFAULT_DURATION[item_type],
        cost=_price_of(result),
        note=note,
    )


def _poi_snapshot(result: POIResult) -> schemas.POI:
    # 复用生成链路的快照口径（门票 unknown 标记等）
    from app.services.schedule import poi_snapshot

    return poi_snapshot(result)


def _floor_for(item: schemas.ItineraryItem) -> int:
    if item.type == "hotel":
        return HOTEL_FLOOR_MIN
    if item.type == "food":
        return DINNER_FLOOR_MIN if "晚餐" in item.title else LUNCH_FLOOR_MIN
    return DAY_START_MIN


def _parse_time(value: str) -> int:
    """把 ``HH:MM`` 解析成自 00:00 起算的分钟数。"""
    try:
        hour, minute = value.split(":", 1)
        parsed = time(hour=int(hour), minute=int(minute))
    except (ValueError, AttributeError) as exc:
        raise EditError(f"时间格式应为 HH:MM：{value}") from exc
    return parsed.hour * 60 + parsed.minute


def _apply_update(item: schemas.ItineraryItem, patch: dict[str, Any]) -> None:
    unknown = set(patch) - _UPDATE_ALLOWED_KEYS
    if unknown:
        raise EditError(f"不支持的更新字段：{', '.join(sorted(unknown))}")

    if patch.get("title") is not None:
        item.title = str(patch["title"])
    if "note" in patch:
        item.note = None if patch["note"] is None else str(patch["note"])
    if patch.get("duration_min") is not None:
        try:
            item.duration_min = max(int(patch["duration_min"]), 0)
        except (TypeError, ValueError) as exc:
            raise EditError("duration_min 必须是非负整数") from exc


async def apply_operations(
    itinerary: schemas.Itinerary,
    operations: list[schemas.EditOperation],
    provider: MapProvider,
) -> schemas.Itinerary:
    """应用编辑操作并返回新版本行程（不落库，由路由层保存）。"""
    days = [day.model_copy(deep=True) for day in itinerary.days]
    destination = itinerary.request.destination
    affected: set[int] = set()
    pinned: dict[str, int] = {}

    for op in operations:
        if isinstance(op, schemas.AddOp):
            day = _validate_day(days, op.day_index)
            poi = await _load_poi(provider, op.poi_id, destination)
            position = _clamp(op.after_index + 1, 0, len(day.items))
            day.items.insert(position, _build_item(poi))
            affected.add(op.day_index)

        elif isinstance(op, schemas.RemoveOp):
            day = _validate_day(days, op.day_index)
            index = next(
                (i for i, item in enumerate(day.items) if item.item_id == op.item_id), None
            )
            if index is None:
                raise EditError(f"行程项不存在：{op.item_id}")
            day.items.pop(index)
            affected.add(op.day_index)

        elif isinstance(op, schemas.MoveOp):
            from_day, from_index = _find_item(days, op.item_id)
            item = days[from_day].items.pop(from_index)
            target_day = _validate_day(days, op.to_day_index)
            to_index = _clamp(op.to_index, 0, len(target_day.items))
            if from_day == op.to_day_index and from_index < to_index:
                to_index -= 1
            target_day.items.insert(to_index, item)
            affected.add(from_day)
            affected.add(op.to_day_index)

        elif isinstance(op, schemas.UpdateOp):
            day_index, item_index = _find_item(days, op.item_id)
            item = days[day_index].items[item_index]
            patch = op.patch.model_dump(exclude_unset=True)
            if patch.get("poi_id"):
                poi = await _load_poi(provider, str(patch["poi_id"]), destination)
                replacement = _build_item(poi)
                replacement.item_id = item.item_id
                days[day_index].items[item_index] = replacement
                item = replacement
            _apply_update(item, {k: v for k, v in patch.items() if k != "poi_id"})
            if patch.get("start_time"):
                pinned[item.item_id] = _parse_time(str(patch["start_time"]))
            affected.add(day_index)

        else:  # pragma: no cover — Pydantic 已限制 op 取值
            raise EditError(f"未知编辑操作：{op}")

    await _recompute(itinerary, days, provider, affected=affected, pinned=pinned)
    return _build_next(itinerary, days)


async def recalculate(
    itinerary: schemas.Itinerary,
    provider: MapProvider,
    day_indexes: list[int] | None = None,
) -> schemas.Itinerary:
    """重算全部或指定日期的路线、时间与预算。"""
    days = [day.model_copy(deep=True) for day in itinerary.days]
    if day_indexes is None:
        affected = set(range(len(days)))
    else:
        affected = set()
        for index in day_indexes:
            _validate_day(days, index)
            affected.add(index)
        if not affected:
            raise EditError("day_indexes 不能为空数组")

    await _recompute(itinerary, days, provider, affected=affected, pinned={})
    return _build_next(itinerary, days)


def _build_next(
    itinerary: schemas.Itinerary, days: list[schemas.DayPlan]
) -> schemas.Itinerary:
    return itinerary.model_copy(
        update={
            "days": days,
            "budget": compute_budget(itinerary.request, days),
            "version": itinerary.version + 1,
        }
    )


async def _recompute(
    itinerary: schemas.Itinerary,
    days: list[schemas.DayPlan],
    provider: MapProvider,
    *,
    affected: set[int],
    pinned: dict[str, int],
) -> None:
    """就地重算受影响日期的路线与时间轴。"""
    if not affected:
        return

    request = itinerary.request
    try:
        city_lng, city_lat, _ = await provider.geocode(request.destination)
        anchor = (city_lng, city_lat)
    except Exception:  # noqa: BLE001 — 未知城市时退化为首个 POI 坐标
        anchor = _first_poi_xy(days) or (0.0, 0.0)

    hotel = next(
        (item.poi for day in days for item in day.items if item.type == "hotel" and item.poi),
        None,
    )
    if hotel is not None:
        anchor = (hotel.lng, hotel.lat)

    for day_index in sorted(affected):
        day = days[day_index]
        cursor = DAY_START_MIN
        prev = anchor
        overflow = False

        for seq, item in enumerate(day.items):
            route_leg = None
            route_min = 0
            if item.poi is not None:
                target = (item.poi.lng, item.poi.lat)
                straight = haversine_m(prev[0], prev[1], target[0], target[1])
                mode = _choose_mode(request.transport, straight)
                result = await provider.route(mode, prev[0], prev[1], target[0], target[1])
                route_leg = schemas.RouteLeg(
                    mode=mode,  # type: ignore[arg-type]
                    distance_m=result.distance_m,
                    duration_min=result.duration_min,
                    polyline=result.polyline,
                )
                route_min = result.duration_min

            if seq == 0:
                earliest = DAY_START_MIN + route_min
                earliest = max(earliest, pinned.get(item.item_id, _floor_for(item)))
            else:
                earliest = cursor + route_min + ROUTE_BUFFER_MIN
                # 用户手动指定的时间优先于类目默认时间窗，但仍不能早于路程所需
                earliest = max(earliest, pinned.get(item.item_id, _floor_for(item)))

            item.start_time = _minutes_to_time(earliest)
            item.end_time = (
                _minutes_to_time(earliest + item.duration_min) if item.duration_min > 0 else None
            )
            item.route_from_prev = route_leg
            if earliest + item.duration_min > DAY_OVERFLOW_MIN:
                overflow = True

            cursor = earliest + item.duration_min
            if item.poi is not None:
                prev = (item.poi.lng, item.poi.lat)

        day.summary = _summary(day, overflow)


def _first_poi_xy(days: list[schemas.DayPlan]) -> tuple[float, float] | None:
    for day in days:
        for item in day.items:
            if item.poi is not None:
                return (item.poi.lng, item.poi.lat)
    return None


def _summary(day: schemas.DayPlan, overflow: bool) -> str:
    attractions = sum(1 for item in day.items if item.type == "attraction")
    meals = sum(1 for item in day.items if item.type == "food")
    hotel = next((item for item in day.items if item.type == "hotel"), None)
    summary = f"游览 {attractions} 个景点，安排 {meals} 餐"
    if hotel is not None:
        summary += f"，入住 {hotel.title.removeprefix('入住 · ')}"
    if overflow:
        summary += "（当天过满，建议移出部分点位）"
    return summary
