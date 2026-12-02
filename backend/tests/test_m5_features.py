"""M5：免登录归属（X-Device-Id）、历史行程列表、收藏、/auth/claim 迁移。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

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


def _generate(client: TestClient, device_id: str | None = None) -> dict:
    headers = {"X-Device-Id": device_id} if device_id else {}
    accepted = client.post("/api/v1/itineraries", json=_PAYLOAD, headers=headers)
    assert accepted.status_code == 202
    body = accepted.json()
    with client.stream("GET", body["stream_url"], headers=headers) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("event:") and "done" in line:
                break
    detail = client.get(f"/api/v1/itineraries/{body['itinerary_id']}")
    assert detail.status_code == 200
    return detail.json()


def test_history_lists_only_own_device() -> None:
    with TestClient(app) as client:
        mine = _generate(client, "dev_m5_a")
        other = _generate(client, "dev_m5_b")

        mine_list = client.get("/api/v1/itineraries", headers={"X-Device-Id": "dev_m5_a"})
        assert mine_list.status_code == 200
        ids = [item["id"] for item in mine_list.json()]
        assert mine["id"] in ids
        assert other["id"] not in ids

        summary = next(item for item in mine_list.json() if item["id"] == mine["id"])
        assert summary["destination"] == "成都"
        assert summary["days"] == 3
        assert summary["favorite"] is False
        assert summary["version"] == 1


def test_history_without_device_returns_empty() -> None:
    with TestClient(app) as client:
        _generate(client, "dev_m5_a")
        response = client.get("/api/v1/itineraries")
        assert response.status_code == 200
        assert response.json() == []


def test_favorite_toggle_marks_snapshot_without_version_bump() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client, "dev_m5_c")
        version = itinerary["version"]

        favorited = client.patch(
            f"/api/v1/itineraries/{itinerary['id']}/favorite", json={"favorite": True}
        )
        assert favorited.status_code == 200
        assert favorited.json()["favorite"] is True
        assert favorited.json()["version"] == version

        # 重新读取：收藏来自表列镜像，payload 同步持久化
        fetched = client.get(f"/api/v1/itineraries/{itinerary['id']}")
        assert fetched.json()["favorite"] is True

        listed = client.get("/api/v1/itineraries", headers={"X-Device-Id": "dev_m5_c"})
        assert listed.json()[0]["favorite"] is True

        # 再编辑内容时收藏不丢失（v2 起编辑类接口校验归属，需带归属头）
        edited = client.post(
            f"/api/v1/itineraries/{itinerary['id']}/recalculate",
            json={"version": version},
            headers={"X-Device-Id": "dev_m5_c"},
        )
        assert edited.status_code == 200
        assert edited.json()["favorite"] is True

        # 收藏 404
        assert (
            client.patch("/api/v1/itineraries/itn_missing/favorite", json={"favorite": True}).status_code
            == 404
        )


def test_claim_migrates_device_itineraries_to_user() -> None:
    with TestClient(app) as client:
        first = _generate(client, "dev_m5_d")
        second = _generate(client, "dev_m5_d")
        _generate(client, "dev_m5_e")  # 不受影响

        claimed = client.post(
            "/api/v1/auth/claim", json={"device_id": "dev_m5_d", "user_id": "usr_01"}
        )
        assert claimed.status_code == 200
        assert claimed.json()["migrated"] == 2

        # 迁移后旧 device 下不再列出
        remaining = client.get("/api/v1/itineraries", headers={"X-Device-Id": "dev_m5_d"})
        assert remaining.json() == []
        other = client.get("/api/v1/itineraries", headers={"X-Device-Id": "dev_m5_e"})
        assert len(other.json()) == 1

        # 行程本身仍可访问，且收藏等列保留
        detail = client.get(f"/api/v1/itineraries/{first['id']}")
        assert detail.status_code == 200
        assert detail.json()["id"] == first["id"]
        assert detail.json()["id"] != second["id"]


def test_claim_validates_payload() -> None:
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/claim", json={"device_id": "", "user_id": "u"}).status_code == 422
        # 未匹配的 device 迁移为 0，幂等
        result = client.post("/api/v1/auth/claim", json={"device_id": "nope", "user_id": "usr_02"})
        assert result.status_code == 200
        assert result.json()["migrated"] == 0


def test_sse_event_payload_unchanged_shape() -> None:
    """回归：M5 字段不进 SSE done 事件的关键结构。"""
    with TestClient(app) as client:
        accepted = client.post("/api/v1/itineraries", json=_PAYLOAD).json()
        with client.stream("GET", accepted["stream_url"]) as response:
            for line in response.iter_lines():
                if line.startswith("data:") and "itinerary" in line:
                    data = json.loads(line.split(":", 1)[1].strip())
                    if "itinerary" in data:
                        assert data["itinerary"]["favorite"] is False
                        assert "device_id" not in data["itinerary"]
                        return
        raise AssertionError("未收到 done 事件")
