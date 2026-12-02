"""API 端到端：成都 3 天生成 → SSE 事件 → 查询行程 → 预算守恒。"""

from __future__ import annotations

import json
from decimal import Decimal

from fastapi.testclient import TestClient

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
    "dietary": ["不吃辣"],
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


def test_generate_chengdu_three_days_end_to_end() -> None:
    with TestClient(app) as client:
        created = client.post("/api/v1/itineraries", json=_PAYLOAD)
        assert created.status_code == 202
        accepted = created.json()
        assert accepted["task_id"].startswith("tsk_")
        assert accepted["itinerary_id"].startswith("itn_")

        events = _read_events(client, accepted["stream_url"])
        names = [name for name, _ in events]
        assert names[0] == "stage"
        assert names[-1] == "done"
        stages = {data["stage"] for name, data in events if name == "stage"}
        assert {"intent", "discovery", "planning", "review", "save"} <= stages

        done_payload = events[-1][1]
        assert done_payload["itinerary_id"] == accepted["itinerary_id"]
        embedded = done_payload["itinerary"]
        assert len(embedded["days"]) == 3

        detail = client.get(f"/api/v1/itineraries/{accepted['itinerary_id']}")
        assert detail.status_code == 200
        body = detail.json()

        assert body["id"] == accepted["itinerary_id"]
        assert body["request"]["destination"] == "成都"
        assert len(body["days"]) == 3
        assert body["provider"] in ("fixture", "amap")
        assert body["coordinate_system"] == "GCJ02"

        budget = body["budget"]
        components = (
            Decimal(budget["tickets"])
            + Decimal(budget["hotels"])
            + Decimal(budget["food"])
            + Decimal(budget["local_transport"])
            + Decimal(budget["intercity_transport"])
        )
        assert Decimal(budget["total"]) == components
        assert abs(Decimal(budget["per_person"]) - Decimal(budget["total"]) / 2) <= Decimal("0.01")
        assert budget["assumptions"]

        for day in body["days"]:
            assert day["items"], "每天至少包含一个行程项"
            times = [item["start_time"] for item in day["items"] if item["start_time"]]
            assert times == sorted(times)


def test_unsupported_destination_emits_error_event() -> None:
    with TestClient(app) as client:
        payload = {**_PAYLOAD, "destination": "巴黎"}
        accepted = client.post("/api/v1/itineraries", json=payload).json()
        events = _read_events(client, accepted["stream_url"])
        last_event, last_data = events[-1]
        assert last_event == "error"
        assert last_data["code"] == "DESTINATION_UNSUPPORTED"
        assert last_data["retryable"] is False


def test_missing_itinerary_returns_404() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/itineraries/itn_does_not_exist").status_code == 404
        assert client.get("/api/v1/itineraries/tsk_does_not_exist/stream").status_code == 404


def test_request_validation_rejects_reversed_dates() -> None:
    with TestClient(app) as client:
        payload = {**_PAYLOAD, "start_date": "2026-11-12", "end_date": "2026-11-10"}
        assert client.post("/api/v1/itineraries", json=payload).status_code == 422
