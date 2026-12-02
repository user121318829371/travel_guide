"""预算估算纯函数（开发文档第 9 章）。

**设计约束**
- 不依赖网络、不依赖 ORM、不依赖任何 Agent，可直接单测。
- 所有金额用 ``Decimal`` 计算，最终保留 2 位小数。
- 费用口径与文档 9.1 对齐：
  ``total = tickets + hotels + food + local_transport + intercity_transport``，
  其中 ``per_person = total / travelers``。
- ``assumptions`` 必须非空（ADR-003：不能让用户把估算误解为实时报价）。

注意：``budget_level`` 决定餐饮与城际交通基准，``hotel_level`` 决定住宿基准，
两者相互独立；城市系数按文档 9.2 的 tier 表映射，未知城市取 1.00。
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from app import schemas

CENT = Decimal("0.01")

# 住宿基准价（元/晚/间），已按档位给出，再乘城市系数
HOTEL_NIGHTLY: dict[str, Decimal] = {
    "hostel": Decimal("180"),
    "3star": Decimal("300"),
    "4star": Decimal("420"),
    "5star": Decimal("900"),
}

HOTEL_LABEL: dict[str, str] = {
    "hostel": "青年旅舍",
    "3star": "三星酒店",
    "4star": "四星酒店",
    "5star": "五星酒店",
}

# 餐饮基准价（元/人/餐）
FOOD_PER_MEAL: dict[str, Decimal] = {
    "economy": Decimal("40"),
    "comfort": Decimal("80"),
    "luxury": Decimal("180"),
}

MEALS_PER_DAY = 2  # 午餐 + 晚餐；早餐并入酒店

# 城市系数（文档 9.2 的 tier 表简化映射）
CITY_FACTOR: dict[str, Decimal] = {
    "北京": Decimal("1.25"),
    "上海": Decimal("1.25"),
    "广州": Decimal("1.25"),
    "深圳": Decimal("1.25"),
    "成都": Decimal("1.10"),
    "杭州": Decimal("1.10"),
    "西安": Decimal("1.10"),
    "重庆": Decimal("1.10"),
    "武汉": Decimal("1.10"),
}
DEFAULT_CITY_FACTOR = Decimal("1.00")

# 往返大交通基准价（元/人，经济档），仅 include_intercity=True 时计入
INTERCITY_BASE: dict[str, Decimal] = {
    "成都": Decimal("800"),
    "北京": Decimal("1200"),
    "西安": Decimal("700"),
    "杭州": Decimal("900"),
}
DEFAULT_INTERCITY_BASE = Decimal("600")
INTERCITY_LEVEL_MULTIPLIER: dict[str, Decimal] = {
    "economy": Decimal("0.80"),
    "comfort": Decimal("1.00"),
    "luxury": Decimal("1.60"),
}

# 市内交通单价（文档 9.2）
TRANSIT_MIN_FARE = Decimal("3")      # 元/人/段
TRANSIT_PER_KM = Decimal("0.35")
DRIVING_PER_KM = Decimal("1.20")
DRIVING_FIXED = Decimal("10")        # 停车费/段
TAXI_PER_KM = Decimal("2.60")
TAXI_FIXED = Decimal("10")           # 起步价/段


def _d(value: float | int | str | Decimal) -> Decimal:
    """把任意数值安全转成 Decimal（避免 float 二进制误差）。"""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def city_factor(destination: str) -> Decimal:
    """城市消费系数；未知城市回落到 1.00。"""
    return CITY_FACTOR.get(destination.strip(), DEFAULT_CITY_FACTOR)


def estimate_rooms(travelers: int) -> int:
    """两人一间，向上取整。"""
    return math.ceil(travelers / 2)


def estimate_nights(day_count: int) -> int:
    """住宿晚数 = 天数 - 1（最后一天返程不再订房）。"""
    return max(day_count - 1, 0)


def leg_cost(leg: schemas.RouteLeg | None, travelers: int) -> Decimal:
    """单段市内交通费用。

    - walk：0
    - transit：按里程折算，保底 3 元/人/段
    - driving / taxi：按里程 + 固定费用（整车，不按人数乘）
    """
    if leg is None:
        return Decimal("0")

    km = _d(leg.distance_m) / Decimal("1000")
    mode = leg.mode

    if mode == "walk":
        return Decimal("0")
    if mode == "transit":
        per_person = max(TRANSIT_MIN_FARE, TRANSIT_PER_KM * km)
        return per_person * travelers
    if mode == "driving":
        return DRIVING_PER_KM * km + DRIVING_FIXED
    if mode == "taxi":
        return TAXI_PER_KM * km + TAXI_FIXED
    # mixed 或未知模式按公交估算，保证不会漏算
    per_person = max(TRANSIT_MIN_FARE, TRANSIT_PER_KM * km)
    return per_person * travelers


def compute_budget(
    request: schemas.TravelRequest,
    days: list[schemas.DayPlan],
) -> schemas.BudgetBreakdown:
    """根据请求与已排程的逐日行程计算预算。"""
    city_factor_value = city_factor(request.destination)
    day_count = len(days)
    rooms = estimate_rooms(request.travelers)
    nights = estimate_nights(day_count)

    # --- 门票：按景点明码票价累加，免费景点为 0 ---
    attraction_items = [
        item for day in days for item in day.items if item.type == "attraction"
    ]
    paid_attractions = [i for i in attraction_items if i.poi and i.poi.ticket_price > 0]
    tickets = (
        sum((item.poi.ticket_price for item in attraction_items if item.poi), Decimal("0"))
        * request.travelers
    )

    # --- 住宿：档位基准价 × 城市系数 × 房间数 × 晚数 ---
    nightly_rate = HOTEL_NIGHTLY[request.hotel_level] * city_factor_value
    hotels = nightly_rate * rooms * nights

    # --- 餐饮：档位基准价 × 每日 2 餐 × 天数 × 人数 × 城市系数 ---
    food_per_meal = FOOD_PER_MEAL[request.budget_level]
    food = (
        food_per_meal * MEALS_PER_DAY * day_count * request.travelers * city_factor_value
    )

    # --- 市内交通：逐段路径距离估算 ---
    local_transport = sum(
        (leg_cost(item.route_from_prev, request.travelers) for day in days for item in day.items),
        Decimal("0"),
    )

    # --- 城际交通：默认 0，勾选后按目的地基准价估算 ---
    intercity_transport = Decimal("0")
    if request.include_intercity:
        base = INTERCITY_BASE.get(request.destination.strip(), DEFAULT_INTERCITY_BASE)
        intercity_transport = (
            base * INTERCITY_LEVEL_MULTIPLIER[request.budget_level] * request.travelers
        )

    total = tickets + hotels + food + local_transport + intercity_transport
    per_person = total / request.travelers if request.travelers else total

    assumptions = [
        f"住宿按{HOTEL_LABEL[request.hotel_level]} {_money(nightly_rate)} 元/晚 × "
        f"{rooms} 间 × {nights} 晚估算（{request.destination}城市系数 {city_factor_value:.2f}），未含实时房价",
        f"餐饮按 {_money(food_per_meal)} 元/人/餐 × 每日 {MEALS_PER_DAY} 餐 × {day_count} 天估算，早餐并入酒店",
        f"门票按景点公开票价累加（共 {len(paid_attractions)} 个收费景点，"
        f"{len(attraction_items) - len(paid_attractions)} 个免费景点），未含讲解与体验项目",
        "市内交通按路径距离估算：步行免费 / 公交 3 元起 / 驾车 1.2 元/km + 停车 10 元 / 打车 2.6 元/km + 起步 10 元",
    ]
    if request.include_intercity:
        assumptions.append("往返大交通按目的地基准价估算，未接入实时机票/火车票价")
    assumptions.append("以上均为静态估算（ADR-003），实际以预订页为准")

    return schemas.BudgetBreakdown(
        tickets=_money(tickets),
        hotels=_money(hotels),
        food=_money(food),
        local_transport=_money(local_transport),
        intercity_transport=_money(intercity_transport),
        total=_money(total),
        per_person=_money(per_person),
        currency="CNY",
        assumptions=assumptions,
    )
