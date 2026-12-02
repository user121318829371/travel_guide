"""v2：门票参考价快照（15 分钟缓存、合规文案、刷新语义）。"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_ticket_price_service
from app.main import app

_PAYLOAD = {
    "destination": "成都",
    "start_date": "2026-11-10",
    "end_date": "2026-11-12",
    "travelers": 2,
    "budget_level": "comfort",
    "preferences": ["美食"],
    "pace": "normal",
    "transport": "mixed",
    "hotel_level": "4star",
}


@pytest.fixture(autouse=True)
def _clear_price_cache() -> None:
    """价格服务是进程级 lru_cache 单例，用例间需清缓存隔离。"""
    get_ticket_price_service()._cache.clear()


def _generate(client: TestClient) -> dict:
    accepted = client.post("/api/v1/itineraries", json=_PAYLOAD)
    assert accepted.status_code == 202
    body = accepted.json()
    with client.stream("GET", body["stream_url"]) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("event:") and "done" in line:
                break
    detail = client.get(f"/api/v1/itineraries/{body['itinerary_id']}")
    assert detail.status_code == 200
    return detail.json()


def test_ticket_prices_snapshot_fields() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        paid = {
            item["poi"]["poi_id"]: item
            for day in itinerary["days"]
            for item in day["items"]
            if item["type"] == "attraction"
            and item["poi"]
            and Decimal(item["poi"]["ticket_price"]) > 0
        }
        assert paid, "fixture 行程应包含收费景点"

        resp = client.get(f"/api/v1/itineraries/{itinerary['id']}/ticket-prices")
        assert resp.status_code == 200
        body = resp.json()

        assert body["cache_ttl_seconds"] == 900
        assert "参考价" in body["disclaimer"]
        assert "实付" not in body["disclaimer"].replace("不承诺实付", "")

        # 免费景点不出参考价；同一景点多日出现只出一条
        poi_ids = [snap["poi_id"] for snap in body["items"]]
        assert len(poi_ids) == len(set(poi_ids))
        assert set(poi_ids) <= set(paid)

        for snap in body["items"]:
            assert Decimal(snap["reference_price"]) > 0
            assert snap["currency"] == "CNY"
            assert snap["source"] == "fixture-ota"
            assert snap["booking_url"].endswith(snap["poi_id"])
            assert snap["fetched_at"]
            assert snap["fresh"] is True
            # 价格在基准价 ±10% 内
            base = Decimal(paid[snap["poi_id"]]["poi"]["ticket_price"])
            diff = abs(Decimal(snap["reference_price"]) - base)
            assert diff <= base * Decimal("0.1") + Decimal("0.01")


def test_ticket_prices_cache_and_refresh() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        url = f"/api/v1/itineraries/{itinerary['id']}/ticket-prices"

        first = client.get(url).json()
        assert first["items"], "应至少有一条收费景点快照"

        # TTL 内第二次命中缓存：fetched_at 与价格不变，fresh=False
        second = client.get(url).json()
        assert all(snap["fresh"] is False for snap in second["items"])
        assert [s["fetched_at"] for s in second["items"]] == [
            s["fetched_at"] for s in first["items"]
        ]
        assert [s["reference_price"] for s in second["items"]] == [
            s["reference_price"] for s in first["items"]
        ]

        # refresh=true 强制重新拉取（同一时间桶内价格一致，但 fresh 标记为 True）
        third = client.get(url, params={"refresh": "true"}).json()
        assert all(snap["fresh"] is True for snap in third["items"])


def test_ticket_prices_expire_after_ttl() -> None:
    """缓存超过 TTL 后重新拉取（直接构造服务，把缓存时间戳拨回过去）。"""
    import time

    from app.core.config import settings

    with TestClient(app) as client:
        itinerary = _generate(client)
        url = f"/api/v1/itineraries/{itinerary['id']}/ticket-prices"

        first = client.get(url).json()
        assert first["items"]

        service = get_ticket_price_service()
        expired = time.time() - settings.TICKET_PRICE_TTL_SECONDS - 1
        for poi_id, (price, fetched_at, _ts) in list(service._cache.items()):
            service._cache[poi_id] = (price, fetched_at, expired)

        second = client.get(url).json()
        assert all(snap["fresh"] is True for snap in second["items"])


def test_ticket_prices_404() -> None:
    with TestClient(app) as client:
        resp = client.get("/api/v1/itineraries/itn_missing/ticket-prices")
        assert resp.status_code == 404
