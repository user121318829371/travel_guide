"""v2 Unsplash 景点配图：Provider 开关、缓存、查询构造、无配图降级。"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app import schemas
from app.services.photos import PhotoService, _query_for
from app.tools.unsplash import PhotoResult, UnsplashProvider


def _poi(poi_id: str, name: str, type_: str = "attraction") -> schemas.POI:
    return schemas.POI(poi_id=poi_id, name=name, type=type_, lng=104.0, lat=30.6)


def _itinerary() -> schemas.Itinerary:
    request = schemas.TravelRequest(
        destination="成都", start_date="2026-11-10", end_date="2026-11-11"
    )
    day = schemas.DayPlan(
        date=request.start_date,
        day_index=0,
        items=[
            schemas.ItineraryItem(
                item_id="itm_1", type="attraction",
                poi=_poi("B001", "武侯祠博物馆"), title="武侯祠博物馆", duration_min=90,
            ),
            schemas.ItineraryItem(
                item_id="itm_2", type="attraction",
                poi=_poi("B002", "青城山"), title="青城山", duration_min=120,
            ),
            schemas.ItineraryItem(
                item_id="itm_3", type="food",
                poi=_poi("B003", "陈麻婆豆腐", "food"), title="陈麻婆豆腐", duration_min=60,
            ),
        ],
    )
    return schemas.Itinerary(
        id="itn_photo", version=1, provider="fixture", coordinate_system="GCJ02",
        request=request, title="成都 1 日行程", days=[day],
        budget=schemas.BudgetBreakdown(
            tickets="0", hotels="0", food="0", local_transport="0",
            intercity_transport="0", total="0", per_person="0",
        ),
        created_at="2026-11-06T00:00:00+00:00",
    )


# --------------------------------------------------------------------- Provider
def test_provider_disabled_without_key() -> None:
    """无有效 Key → enabled=False 且不发请求、返回空。"""
    provider = UnsplashProvider("")
    assert provider.enabled is False
    assert asyncio.run(provider.search_photos("Chengdu temple")) == []

    placeholder = UnsplashProvider("dev-unsplash-key")
    assert placeholder.enabled is False
    assert asyncio.run(placeholder.search_photos("Chengdu temple")) == []


def test_provider_enabled_with_key_and_parses_credit() -> None:
    provider = UnsplashProvider("real-key-for-test")
    assert provider.enabled is True

    payload = {
        "results": [
            {
                "id": "photo-1",
                "urls": {"regular": "https://images.unsplash.com/photo-1"},
                "color": "#123456",
                "links": {"html": "https://unsplash.com/photos/photo-1"},
                "user": {"name": "Zhang San", "username": "zhangsan"},
            },
            {"id": "photo-2", "urls": {}},  # 缺 url → 丢弃
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        # 断言请求带了 client_id 与英文 query
        assert request.url.params["client_id"] == "real-key-for-test"
        assert request.url.params["query"] == "Chengdu temple"
        return httpx.Response(200, json=payload)

    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    photos = asyncio.run(provider.search_photos("Chengdu temple"))
    assert len(photos) == 1
    photo = photos[0]
    assert photo.url == "https://images.unsplash.com/photo-1"
    # 合规：署名含作者名与 Unsplash，链接带 UTM
    assert "Zhang San" in photo.credit_text and "Unsplash" in photo.credit_text
    assert "utm_source=travel_guide" in photo.credit_link

    # 缓存命中：第二次调用不再发请求
    calls: list[int] = []

    def counting_handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=payload)

    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(counting_handler))
    assert len(asyncio.run(provider.search_photos("Chengdu temple"))) == 1
    assert calls == []


def test_provider_returns_empty_on_http_error() -> None:
    provider = UnsplashProvider("real-key-for-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"errors": ["Rate Limit Exceeded"]})

    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert asyncio.run(provider.search_photos("Chengdu temple")) == []


# ---------------------------------------------------------------------- Service
def test_query_uses_english_city_and_theme() -> None:
    assert _query_for("Chengdu", _poi("B1", "武侯祠博物馆")) == "Chengdu museum"
    assert _query_for("Chengdu", _poi("B2", "青城山")) == "Chengdu mountain landscape"
    assert _query_for("Chengdu", _poi("B3", "宽窄巷子")) == "Chengdu travel landmark"


class _FakePhotoProvider:
    enabled = True

    def __init__(self) -> None:
        self.queries: list[str] = []

    async def search_photos(self, query: str, per_page: int = 6) -> list[PhotoResult]:
        self.queries.append(query)
        # 每个 query 返回 2 张不同图，用于验证轮转分配
        return [
            PhotoResult(
                photo_id=f"{query}-a", url="https://img/a", credit_text="Photo by A on Unsplash",
                credit_link="https://unsplash.com/photos/a?utm_source=travel_guide",
            ),
            PhotoResult(
                photo_id=f"{query}-b", url="https://img/b", credit_text="Photo by B on Unsplash",
                credit_link="https://unsplash.com/photos/b?utm_source=travel_guide",
            ),
        ]


def test_attach_photos_fills_attractions_only() -> None:
    itinerary = _itinerary()
    service = PhotoService(_FakePhotoProvider())
    count = asyncio.run(service.attach(itinerary))

    assert count == 2
    items = itinerary.days[0].items
    # 景点有图与署名（含链接）
    assert items[0].poi.photo_url and items[0].poi.photo_credit
    assert items[0].poi.photo_credit_link
    assert "unsplash.com/photos" in items[0].poi.photo_credit_link
    assert items[1].poi.photo_url and items[1].poi.photo_credit
    # 餐饮不配图
    assert items[2].poi.photo_url is None


def test_attach_photos_disabled_provider_is_noop() -> None:
    itinerary = _itinerary()
    service = PhotoService(_FakeInactiveProvider())
    assert asyncio.run(service.attach(itinerary)) == 0
    assert all(i.poi.photo_url is None for i in itinerary.days[0].items)


def test_attach_photos_tolerates_provider_exception() -> None:
    """Provider 抛异常时只降级为无图，不向外扩散。"""
    itinerary = _itinerary()
    service = PhotoService(_ExplodingProvider())
    assert asyncio.run(service.attach(itinerary)) == 0


class _FakeInactiveProvider:
    enabled = False

    async def search_photos(self, query: str, per_page: int = 6) -> list[PhotoResult]:
        raise AssertionError("不应被调用")


class _ExplodingProvider:
    enabled = True

    async def search_photos(self, query: str, per_page: int = 6) -> list[PhotoResult]:
        raise httpx.ConnectError("boom")
