"""M3 行程编辑 API：增删改移、增量重算、乐观锁与配置端点。"""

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


def _generate(client: TestClient) -> dict:
    accepted = client.post("/api/v1/itineraries", json=_PAYLOAD).json()
    with client.stream("GET", accepted["stream_url"]) as response:
        event_name = ""
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and event_name == "done":
                return json.loads(line.split(":", 1)[1].strip())["itinerary"]
    raise AssertionError("未收到 done 事件")


def _assert_budget_consistent(itinerary: dict) -> None:
    budget = itinerary["budget"]
    components = sum(
        Decimal(budget[key])
        for key in ("tickets", "hotels", "food", "local_transport", "intercity_transport")
    )
    assert Decimal(budget["total"]) == components
    assert abs(Decimal(budget["per_person"]) - components / 2) <= Decimal("0.01")


def _assert_timeline_ordered(itinerary: dict) -> None:
    for day in itinerary["days"]:
        times = [item["start_time"] for item in day["items"] if item["start_time"]]
        assert times == sorted(times), f"D{day['day_index'] + 1} 时间轴未单调递增"
        for item in day["items"][1:]:
            if item["poi"]:
                assert item["route_from_prev"] is not None


def test_remove_recomputes_route_and_budget() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        target = itinerary["days"][0]["items"][1]
        assert target["item_id"]

        before_tickets = Decimal(itinerary["budget"]["tickets"])
        response = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {
                        "op": "remove",
                        "day_index": 0,
                        "item_id": target["item_id"],
                    }
                ],
            },
        )
        assert response.status_code == 200
        updated = response.json()

        assert updated["version"] == itinerary["version"] + 1
        assert len(updated["days"][0]["items"]) == len(itinerary["days"][0]["items"]) - 1
        assert target["item_id"] not in {i["item_id"] for i in updated["days"][0]["items"]}
        # 删除收费景点后门票应减少
        if target["type"] == "attraction" and Decimal(target["cost"]) > 0:
            assert Decimal(updated["budget"]["tickets"]) < before_tickets

        _assert_budget_consistent(updated)
        _assert_timeline_ordered(updated)


def test_add_poi_and_stale_version_conflict() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        search = client.get(
            "/api/v1/pois/search",
            params={"city": "成都", "keywords": "杜甫草堂", "types": "attraction"},
        )
        assert search.status_code == 200
        body = search.json()
        assert body["total"] >= 1
        poi_id = body["items"][0]["poi_id"]

        response = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {"op": "add", "day_index": 0, "after_index": 0, "poi_id": poi_id}
                ],
            },
        )
        assert response.status_code == 200
        updated = response.json()
        assert updated["days"][0]["items"][1]["poi"]["poi_id"] == poi_id
        _assert_budget_consistent(updated)
        _assert_timeline_ordered(updated)

        # 用旧版本再次提交必须 409
        stale = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {"op": "remove", "day_index": 0, "item_id": updated["days"][0]["items"][0]["item_id"]}
                ],
            },
        )
        assert stale.status_code == 409


def test_move_item_across_days() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        item = itinerary["days"][0]["items"][0]

        response = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {
                        "op": "move",
                        "item_id": item["item_id"],
                        "to_day_index": 1,
                        "to_index": 0,
                    }
                ],
            },
        )
        assert response.status_code == 200
        updated = response.json()
        assert item["item_id"] in {i["item_id"] for i in updated["days"][1]["items"]}
        assert item["item_id"] not in {i["item_id"] for i in updated["days"][0]["items"]}
        _assert_budget_consistent(updated)
        _assert_timeline_ordered(updated)


def test_update_time_and_duration() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        item = itinerary["days"][0]["items"][1]

        response = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {
                        "op": "update",
                        "item_id": item["item_id"],
                        "patch": {"start_time": "19:00", "duration_min": 60},
                    }
                ],
            },
        )
        assert response.status_code == 200
        updated = response.json()
        target = updated["days"][0]["items"][1]
        assert target["start_time"].startswith("19:00")
        assert target["duration_min"] == 60
        assert target["end_time"].startswith("20:00")
        _assert_timeline_ordered(updated)


def test_replace_poi_keeps_item_id() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        item = itinerary["days"][0]["items"][0]

        search = client.get(
            "/api/v1/pois/search",
            params={"city": "成都", "keywords": "文殊院", "types": "attraction"},
        )
        poi_id = search.json()["items"][0]["poi_id"]

        response = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {"op": "update", "item_id": item["item_id"], "patch": {"poi_id": poi_id}}
                ],
            },
        )
        assert response.status_code == 200
        updated = response.json()
        replaced = updated["days"][0]["items"][0]
        assert replaced["item_id"] == item["item_id"]
        assert replaced["poi"]["poi_id"] == poi_id
        _assert_budget_consistent(updated)


def test_invalid_edit_returns_400() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)
        missing = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [{"op": "remove", "day_index": 0, "item_id": "itm_missing"}],
            },
        )
        assert missing.status_code == 400

        bad_day = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}",
            json={
                "version": itinerary["version"],
                "operations": [
                    {
                        "op": "remove",
                        "day_index": 99,
                        "item_id": itinerary["days"][0]["items"][0]["item_id"],
                    }
                ],
            },
        )
        assert bad_day.status_code == 400


def test_recalculate_and_config() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client)

        response = client.post(
            f"/api/v1/itineraries/{itinerary['id']}/recalculate",
            json={"version": itinerary["version"], "day_indexes": [1]},
        )
        assert response.status_code == 200
        updated = response.json()
        assert updated["version"] == itinerary["version"] + 1
        _assert_budget_consistent(updated)
        _assert_timeline_ordered(updated)

        config = client.get("/api/v1/config")
        assert config.status_code == 200
        body = config.json()
        assert "成都" in body["supported_cities"]
        assert body["coordinate_system"] == "GCJ02"
        assert body["route_buffer_min"] == 10
