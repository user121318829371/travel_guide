"""M4：静态地图、只读分享、限流、SSE 闸门与指标。"""

from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from app.api import deps
from app.core.config import settings
from app.core.ratelimit import ConcurrentConnectionGate, SlidingWindowLimiter
from app.main import app

_PAYLOAD = {
    "destination": "成都",
    "start_date": "2026-11-10",
    "end_date": "2026-11-12",
    "travelers": 2,
    "budget_level": "comfort",
    "preferences": ["美食", "人文历史"],
    "pace": "normal",
    "transport": "mixed",
    "hotel_level": "4star",
}


def _read_events(client: TestClient, stream_url: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    event_name = ""
    with client.stream("GET", stream_url) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                events.append((event_name, json.loads(line.split(":", 1)[1].strip())))
    return events


def _generate(client: TestClient) -> dict:
    accepted = client.post("/api/v1/itineraries", json=_PAYLOAD).json()
    events = _read_events(client, accepted["stream_url"])
    assert events[-1][0] == "done"
    detail = client.get(f"/api/v1/itineraries/{accepted['itinerary_id']}")
    assert detail.status_code == 200
    return detail.json()


# ---------------------------------------------------------------------------
# static-map
# ---------------------------------------------------------------------------


def test_static_map_falls_back_to_svg_with_points_and_legend() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        response = client.get(
            f"/api/v1/itineraries/{itinerary['id']}/static-map", params={"w": 640, "h": 360}
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/svg+xml")
        assert response.headers["cache-control"] == "private, max-age=300"

        svg = response.text
        assert '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"' in svg
        assert "<circle" in svg and "<path" in svg
        assert "景点" in svg and "D1" in svg


def test_static_map_day_index_filters_other_days() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        response = client.get(
            f"/api/v1/itineraries/{itinerary['id']}/static-map", params={"day_index": 1}
        )

        assert response.status_code == 200
        svg = response.text
        assert ">D2<" in svg
        assert ">D1<</text>" not in svg


def test_static_map_missing_itinerary_and_invalid_size() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/itineraries/itn_missing/static-map").status_code == 404
        assert (
            client.get("/api/v1/itineraries/itn_missing/static-map", params={"w": 100}).status_code
            == 422
        )


# ---------------------------------------------------------------------------
# 分享短链
# ---------------------------------------------------------------------------


def test_share_is_idempotent_and_frozen_after_edit() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        created = client.post(f"/api/v1/itineraries/{itinerary['id']}/share")
        assert created.status_code == 200
        share = created.json()
        assert share["share_id"].startswith("shr_")
        assert share["share_url"] == f"/s/{share['share_id']}"
        assert share["read_only"] is True
        assert share["version"] == itinerary["version"]

        repeated = client.post(f"/api/v1/itineraries/{itinerary['id']}/share").json()
        assert repeated["share_id"] == share["share_id"]

        snapshot = client.get(f"/api/v1/shares/{share['share_id']}")
        assert snapshot.status_code == 200
        assert snapshot.json()["id"] == itinerary["id"]

        # 编辑后版本 +1，生成新链接；旧链接仍返回冻结版本
        edited = client.post(
            f"/api/v1/itineraries/{itinerary['id']}/recalculate",
            json={"version": itinerary["version"]},
        )
        assert edited.status_code == 200
        new_share = client.post(f"/api/v1/itineraries/{itinerary['id']}/share").json()
        assert new_share["share_id"] != share["share_id"]
        assert new_share["version"] == itinerary["version"] + 1

        old_snapshot = client.get(f"/api/v1/shares/{share['share_id']}").json()
        assert old_snapshot["version"] == itinerary["version"]

        # 分享接口只读：PATCH / DELETE 均不可用
        assert client.patch(f"/api/v1/shares/{share['share_id']}", json={}).status_code == 405
        assert client.delete(f"/api/v1/shares/{share['share_id']}").status_code == 405


def test_share_missing_itinerary_and_share_id() -> None:
    with TestClient(app) as client:
        assert client.post("/api/v1/itineraries/itn_missing/share").status_code == 404
        assert client.get("/api/v1/shares/shr_missing").status_code == 404


# ---------------------------------------------------------------------------
# 限流 / SSE 闸门
# ---------------------------------------------------------------------------


def test_generate_endpoint_returns_429_with_retry_after() -> None:
    with TestClient(app) as client:
        settings.RATE_LIMIT_ENABLED = True
        deps.generate_limiter.limit = 2
        deps.generate_limiter.reset()
        try:
            first = client.post("/api/v1/itineraries", json=_PAYLOAD)
            second = client.post("/api/v1/itineraries", json=_PAYLOAD)
            third = client.post("/api/v1/itineraries", json=_PAYLOAD)
        finally:
            settings.RATE_LIMIT_ENABLED = False
            deps.generate_limiter.limit = settings.RATE_LIMIT_GENERATE

        assert first.status_code == 202
        assert second.status_code == 202
        assert third.status_code == 429
        assert int(third.headers["retry-after"]) >= 1
        assert third.headers["x-ratelimit-remaining"] == "0"


def test_query_endpoint_rate_limit() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        settings.RATE_LIMIT_ENABLED = True
        deps.query_limiter.limit = 2
        deps.query_limiter.reset()
        try:
            codes = [
                client.get(f"/api/v1/itineraries/{itinerary['id']}").status_code
                for _ in range(3)
            ]
        finally:
            settings.RATE_LIMIT_ENABLED = False
            deps.query_limiter.limit = settings.RATE_LIMIT_QUERY_PER_MINUTE

        assert codes == [200, 200, 429]


def test_sliding_window_limiter_expires_events() -> None:
    limiter = SlidingWindowLimiter(1, 0.05)
    assert limiter.allow("ip")[0] is True
    assert limiter.allow("ip")[0] is False
    # 留足余量：Windows 定时器精度约 15.6ms，sleep 0.06 偶尔仍落在窗口内
    time.sleep(0.2)
    assert limiter.allow("ip")[0] is True


def test_concurrent_connection_gate_per_key() -> None:
    gate = ConcurrentConnectionGate(2)
    assert gate.acquire("1.1.1.1") is True
    assert gate.acquire("1.1.1.1") is True
    assert gate.acquire("1.1.1.1") is False
    assert gate.acquire("2.2.2.2") is True
    gate.release("1.1.1.1")
    assert gate.acquire("1.1.1.1") is True


def test_sse_gate_released_after_stream_finishes() -> None:
    with TestClient(app) as client:
        accepted = client.post("/api/v1/itineraries", json=_PAYLOAD).json()
        _read_events(client, accepted["stream_url"])
        assert deps.sse_gate.active("testclient") == 0


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------


def test_metrics_endpoint_exposes_http_and_generation_series() -> None:
    with TestClient(app) as client:
        _generate(client)
        response = client.get("/api/v1/metrics")
        assert response.status_code == 200
        assert "text/plain" in response.headers["content-type"]

        body = response.text
        assert "# TYPE http_requests_total counter" in body
        assert 'http_requests_total{method="GET"' in body
        assert "# TYPE http_request_duration_seconds histogram" in body
        assert 'generation_tasks_total{status="done"} 1' in body
        assert "# TYPE sse_connections_active gauge" in body
