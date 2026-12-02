"""确定性排程单测：时间窗、跨天、忌口过滤、多城市可用性。"""

from __future__ import annotations

from datetime import date

import pytest

from app import schemas
from app.services.fixtures import FixtureMapProvider
from app.services.intent import build_profile
from app.services.schedule import build_days


def _request(**overrides) -> schemas.TravelRequest:
    base = dict(
        destination="成都",
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 12),
        travelers=2,
        preferences=["美食", "人文历史"],
        pace="normal",
        hotel_level="4star",
    )
    base.update(overrides)
    return schemas.TravelRequest(**base)


async def _build(request: schemas.TravelRequest) -> list[schemas.DayPlan]:
    provider = FixtureMapProvider()
    profile = build_profile(request)
    city_lng, city_lat, _ = await provider.geocode(request.destination)
    attractions = await provider.poi_search("", request.destination, "attraction", 30)
    foods = await provider.poi_search("", request.destination, "food", 30)
    hotels = await provider.poi_search("", request.destination, "hotel", 20)
    return await build_days(
        profile,
        provider,
        city_lng=city_lng,
        city_lat=city_lat,
        attractions=attractions,
        foods=foods,
        hotels=hotels,
    )


async def test_chengdu_three_days_structure() -> None:
    days = await _build(_request())

    assert len(days) == 3
    assert all(day.date == date(2026, 11, 10 + i) for i, day in enumerate(days))

    total_attractions = 0
    for day in days:
        types = [item.type for item in day.items]
        assert "food" in types, "每天必须包含餐饮"
        assert types.count("food") >= 2, "午餐 + 晚餐"
        total_attractions += types.count("attraction")

    assert total_attractions >= 6, "3 天至少 6 个景点"
    # 最后一晚不订房
    assert sum(1 for day in days for item in day.items if item.type == "hotel") == 2


async def test_items_do_not_overlap_within_a_day() -> None:
    days = await _build(_request(pace="intense"))

    for day in days:
        cursor = -1
        for item in day.items:
            assert item.start_time is not None
            start = item.start_time.hour * 60 + item.start_time.minute
            assert start >= cursor, f"{day.date} 出现时间重叠：{item.title}"
            cursor = start + item.duration_min


async def test_spicy_food_filtered_when_requested() -> None:
    days = await _build(_request(dietary=["不吃辣"]))
    names = [item.poi.name for day in days for item in day.items if item.type == "food"]
    assert names
    assert all("辣" not in n and "火锅" not in n and "串串" not in n and "麻婆" not in n for n in names)


async def test_other_fixture_cities_generate() -> None:
    for city in ("北京", "西安"):
        days = await _build(_request(destination=city, end_date=date(2026, 11, 11)))
        assert len(days) == 2
        assert any(item.type == "attraction" for day in days for item in day.items)


async def test_route_legs_are_attached_and_use_transport_mode() -> None:
    days = await _build(_request(transport="walk", preferences=["人文历史"]))
    legs = [item.route_from_prev for day in days for item in day.items if item.route_from_prev]
    assert legs
    assert all(leg.mode in ("walk", "transit") for leg in legs)
    assert all(leg.distance_m >= 0 and leg.duration_min >= 1 for leg in legs)


async def test_unknown_city_rejected() -> None:
    provider = FixtureMapProvider()
    with pytest.raises(ValueError):
        await provider.geocode("巴黎")
    assert provider.is_destination_supported(104.0657, 30.6595)
    assert not provider.is_destination_supported(2.3522, 48.8566)
