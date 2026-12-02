"""预算纯函数单测（文档要求覆盖率 ≥ 90%）。"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from app import schemas
from app.services.budget import compute_budget, leg_cost


def _poi(poi_id: str, name: str, poi_type: str, price: str) -> schemas.POI:
    return schemas.POI(
        poi_id=poi_id,
        name=name,
        type=poi_type,
        lng=104.06,
        lat=30.66,
        ticket_price=Decimal(price),
        ticket_source="estimated",
    )


def _item(
    item_id: str,
    item_type: str,
    price: str,
    *,
    poi: schemas.POI | None = None,
    route: schemas.RouteLeg | None = None,
) -> schemas.ItineraryItem:
    return schemas.ItineraryItem(
        item_id=item_id,
        type=item_type,  # type: ignore[arg-type]
        poi=poi,
        title=item_id,
        start_time=time(9, 0),
        duration_min=60,
        cost=Decimal(price),
        route_from_prev=route,
    )


def _day(day_index: int, items: list[schemas.ItineraryItem]) -> schemas.DayPlan:
    return schemas.DayPlan(
        date=date(2026, 11, 10 + day_index), day_index=day_index, items=items
    )


def _request(**overrides) -> schemas.TravelRequest:
    base = dict(
        destination="成都",
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 12),
        travelers=2,
        budget_level="comfort",
        hotel_level="4star",
        transport="mixed",
    )
    base.update(overrides)
    return schemas.TravelRequest(**base)


def _three_days() -> list[schemas.DayPlan]:
    ticket = _poi("A1", "武侯祠", "attraction", "60")
    transit = schemas.RouteLeg(
        mode="transit", distance_m=800, duration_min=10, polyline=[(0, 0), (1, 1)]
    )
    driving = schemas.RouteLeg(
        mode="driving", distance_m=5000, duration_min=15, polyline=[(0, 0), (1, 1)]
    )
    return [
        _day(0, [_item("d0-0", "attraction", "60", poi=ticket, route=transit),
                 _item("d0-1", "hotel", "450")]),
        _day(1, [_item("d1-0", "attraction", "0", poi=_poi("A2", "宽窄巷子", "attraction", "0"),
                       route=driving),
                 _item("d1-1", "hotel", "450")]),
        _day(2, [_item("d2-0", "food", "80")]),
    ]


def test_budget_matches_document_formula() -> None:
    budget = compute_budget(_request(), _three_days())

    # 门票：60（第二个景点免费）× 2 人
    assert budget.tickets == Decimal("120.00")
    # 住宿：420 × 1.10 × 1 间 × 2 晚
    assert budget.hotels == Decimal("924.00")
    # 餐饮：80 × 2 餐 × 3 天 × 2 人 × 1.10
    assert budget.food == Decimal("1056.00")
    # 市内交通：公交 max(3, 0.35×0.8)=3×2 人 + 驾车 1.2×5+10
    assert budget.local_transport == Decimal("22.00")
    assert budget.intercity_transport == Decimal("0.00")
    assert budget.total == Decimal("2122.00")
    assert budget.per_person == Decimal("1061.00")
    assert len(budget.assumptions) >= 5
    assert any("未含实时房价" in a for a in budget.assumptions)


def test_single_day_has_no_hotel_cost() -> None:
    budget = compute_budget(
        _request(end_date=date(2026, 11, 10)),
        [_day(0, [_item("d0-0", "attraction", "60")])],
    )
    assert budget.hotels == Decimal("0.00")
    assert budget.food == Decimal("352.00")  # 80×2×1×2×1.10


def test_intercity_only_when_enabled() -> None:
    days = _three_days()
    off = compute_budget(_request(include_intercity=False), days)
    on = compute_budget(_request(include_intercity=True), days)
    assert on.intercity_transport == Decimal("1600.00")  # 800 × 1.0 × 2 人
    assert on.total - off.total == Decimal("1600.00")
    assert any("往返大交通" in a for a in on.assumptions)


def test_travelers_rounding_and_city_factor() -> None:
    budget = compute_budget(
        _request(travelers=3, destination="北京"),
        [_day(0, [_item("d0-0", "attraction", "60", poi=_poi("A1", "故宫", "attraction", "60")),
                  _item("d0-1", "hotel", "900")])],
    )
    assert budget.tickets == Decimal("180.00")
    assert budget.hotels == Decimal("0.00")  # 一天行程不订房
    assert budget.per_person == budget.total / 3


def test_leg_cost_modes() -> None:
    assert leg_cost(None, 2) == Decimal("0")
    walk = schemas.RouteLeg(mode="walk", distance_m=1000, duration_min=12, polyline=[])
    assert leg_cost(walk, 2) == Decimal("0")

    transit = schemas.RouteLeg(mode="transit", distance_m=1000, duration_min=8, polyline=[])
    assert leg_cost(transit, 2) == Decimal("6")  # 保底 3 元/人 × 2 人

    taxi = schemas.RouteLeg(mode="taxi", distance_m=10000, duration_min=25, polyline=[])
    assert leg_cost(taxi, 2) == Decimal("36.0")  # 2.6×10 + 10

    driving = schemas.RouteLeg(mode="driving", distance_m=10000, duration_min=20, polyline=[])
    assert leg_cost(driving, 2) == Decimal("22.0")  # 1.2×10 + 10


def test_empty_days_yields_zero_total() -> None:
    """没有任何行程项时，四项均为 0，不应崩溃。"""
    budget = compute_budget(_request(), [])
    assert budget.total == Decimal("0.00")
    assert budget.per_person == Decimal("0.00")


def test_compute_budget_uses_decimal_two_places() -> None:
    request = _request(destination="未知城市", travelers=2)
    budget = compute_budget(request, [_day(0, [])])
    # 未知城市系数 1.00，餐饮 80×2×1×2×1.00
    assert budget.food == Decimal("320.00")
    assert budget.total.as_tuple().exponent == -2
