"""M2 四 Agent 链路测试：四城市成功率、候选闭包、ReAct 上限、预算修订。"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any

import pytest

from app import schemas
from app.agents.budget_agent import BudgetAgent, estimate_missing_tickets
from app.agents.discovery_agent import DiscoveryAgent
from app.agents.planner_agent import PlannerAgent
from app.services.fixtures import FixtureMapProvider
from app.services.intent import build_profile
from app.services.orchestrator import Orchestrator

CITIES = ["成都", "北京", "西安", "杭州"]


def _request(destination: str, days: int = 3, **overrides: Any) -> schemas.TravelRequest:
    payload: dict[str, Any] = {
        "destination": destination,
        "start_date": date(2026, 11, 10),
        "end_date": date(2026, 11, 10) + timedelta(days=days - 1),
        "travelers": 2,
        "preferences": ["人文历史", "美食"],
        "pace": "normal",
        "hotel_level": "4star",
        "dietary": ["不吃辣"],
    }
    payload.update(overrides)
    return schemas.TravelRequest(**payload)


class _MemoryRepository:
    def __init__(self) -> None:
        self.saved: dict[str, schemas.Itinerary] = {}

    async def save(
        self, itinerary: schemas.Itinerary, device_id: str | None = None
    ) -> None:
        self.saved[itinerary.id] = itinerary


@pytest.mark.parametrize("city", CITIES)
async def test_four_cities_generate_without_hallucination(city: str) -> None:
    provider = FixtureMapProvider()
    request = _request(city)
    profile = build_profile(request)
    candidates = await DiscoveryAgent(provider).run(profile)

    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    itinerary = await Orchestrator(provider, _MemoryRepository()).generate(
        request, emit=emit
    )

    assert len(itinerary.days) == 3
    # 每个景点/餐饮/酒店都必须来自 Discovery 的候选集（无幻觉地名）
    allowed = candidates.poi_ids
    placed = [
        item
        for day in itinerary.days
        for item in day.items
        if item.poi is not None
    ]
    assert placed, f"{city} 未排出任何点位"
    assert all(item.poi.poi_id in allowed for item in placed)
    assert any(item.type == "attraction" for item in placed)
    assert len([name for name, _ in events if name == "stage"]) >= 5
    stages = {data["stage"] for name, data in events if name == "stage"}
    assert {"intent", "discovery", "planning", "review", "save"} <= stages


async def test_react_step_limit() -> None:
    provider = FixtureMapProvider()
    profile = build_profile(_request("成都", days=10))
    candidates = await DiscoveryAgent(provider, max_steps=3).run(profile)
    assert len(candidates.trace) <= 3
    assert candidates.trace[0].action == "poi_search"

    default_candidates = await DiscoveryAgent(provider).run(profile)
    assert len(default_candidates.trace) <= 8


async def test_budget_review_revises_and_reports() -> None:
    provider = FixtureMapProvider()
    request = _request("成都", total_budget=300, hotel_level="5star")
    profile = build_profile(request)
    candidates = await DiscoveryAgent(provider).run(profile)
    days = await PlannerAgent(provider).run(candidates, profile)

    review = BudgetAgent().review(days, profile, candidates)
    assert any(issue.code == "BUDGET_OVER" for issue in review.issues)
    assert review.fixes, "超预算时应输出结构化修订指令"

    itinerary = await Orchestrator(provider, _MemoryRepository()).generate(request)
    assert any("自动修订" in tip for tip in itinerary.tips)
    assert any("评审提示" in tip for tip in itinerary.tips)


def test_missing_ticket_is_estimated() -> None:
    poi = schemas.POI(
        poi_id="TEST-A01",
        name="测试景点",
        type="attraction",
        lng=120.0,
        lat=30.0,
        ticket_price=0,
        ticket_source="unknown",
    )
    item = schemas.ItineraryItem(
        item_id="d0-0",
        type="attraction",
        poi=poi,
        title=poi.name,
        start_time=time(9, 0),
        duration_min=90,
        cost=0,
    )
    day = schemas.DayPlan(date=date(2026, 11, 10), day_index=0, items=[item])

    assert estimate_missing_tickets([day]) == 1
    assert poi.ticket_source == "estimated"
    assert poi.ticket_price > 0
    assert item.cost == poi.ticket_price
