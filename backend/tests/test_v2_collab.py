"""v2 多人协作：邀请链接、加入、编辑权限、成员列表、历史列表角色、退出。"""

from __future__ import annotations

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

OWNER = "dev_collab_owner"
EDITOR = "dev_collab_editor"
STRANGER = "dev_collab_stranger"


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


def _remove_first_poi(client: TestClient, itinerary: dict, device_id: str | None):
    """对行程发一次 remove 编辑；返回响应对象。"""
    headers = {"X-Device-Id": device_id} if device_id else {}
    target = itinerary["days"][0]["items"][1]
    return client.patch(
        f"/api/v1/itineraries/{itinerary['id']}",
        json={
            "version": itinerary["version"],
            "operations": [
                {"op": "remove", "day_index": 0, "item_id": target["item_id"]}
            ],
        },
        headers=headers,
    )


def _create_invite(client: TestClient, itinerary_id: str, device_id: str) -> dict:
    response = client.post(
        f"/api/v1/itineraries/{itinerary_id}/collab-invite",
        headers={"X-Device-Id": device_id},
    )
    assert response.status_code == 200
    return response.json()


def test_invite_create_idempotent_and_owner_only() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client, OWNER)

        first = _create_invite(client, itinerary["id"], OWNER)
        assert first["token"].startswith("civ_")
        assert first["invite_url"] == f"/collab/{first['token']}"
        assert first["itinerary_id"] == itinerary["id"]

        # 幂等：重复创建返回同一 token
        second = _create_invite(client, itinerary["id"], OWNER)
        assert second["token"] == first["token"]

        # 非所有者 403
        forbidden = client.post(
            f"/api/v1/itineraries/{itinerary['id']}/collab-invite",
            headers={"X-Device-Id": STRANGER},
        )
        assert forbidden.status_code == 403
        # 缺少归属头也 403（行程有主）
        assert (
            client.post(f"/api/v1/itineraries/{itinerary['id']}/collab-invite").status_code
            == 403
        )
        # 行程不存在 404
        assert (
            client.post(
                "/api/v1/itineraries/itn_missing/collab-invite",
                headers={"X-Device-Id": OWNER},
            ).status_code
            == 404
        )


def test_join_flow_and_edit_permission() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client, OWNER)
        invite = _create_invite(client, itinerary["id"], OWNER)

        # 预览公开（无需归属头）
        preview = client.get(f"/api/v1/collab/{invite['token']}")
        assert preview.status_code == 200
        info = preview.json()
        assert info["itinerary_id"] == itinerary["id"]
        assert info["title"] == itinerary["title"]
        assert info["days"] == len(itinerary["days"])
        assert info["member_count"] == 0

        # 未加入前：他人无法编辑，匿名也无法编辑
        assert _remove_first_poi(client, itinerary, STRANGER).status_code == 403
        assert _remove_first_poi(client, itinerary, None).status_code == 403

        # 加入协作
        joined = client.post(
            f"/api/v1/collab/{invite['token']}/join", headers={"X-Device-Id": EDITOR}
        )
        assert joined.status_code == 200
        assert joined.json()["role"] == "editor"
        assert joined.json()["itinerary_id"] == itinerary["id"]
        # 幂等：重复加入
        again = client.post(
            f"/api/v1/collab/{invite['token']}/join", headers={"X-Device-Id": EDITOR}
        )
        assert again.status_code == 200
        assert again.json()["role"] == "editor"

        # 所有者加入自己行程 → owner，不产生成员
        self_join = client.post(
            f"/api/v1/collab/{invite['token']}/join", headers={"X-Device-Id": OWNER}
        )
        assert self_join.json()["role"] == "owner"

        # 协作者可编辑，版本递增
        edited = _remove_first_poi(client, itinerary, EDITOR)
        assert edited.status_code == 200
        assert edited.json()["version"] == itinerary["version"] + 1

        # 加入后预览成员数 +1
        assert client.get(f"/api/v1/collab/{invite['token']}").json()["member_count"] == 1

        # 加入需要归属头 / 坏 token 404
        assert client.post(f"/api/v1/collab/{invite['token']}/join").status_code == 400
        assert (
            client.post(
                "/api/v1/collab/civ_missing/join", headers={"X-Device-Id": STRANGER}
            ).status_code
            == 404
        )


def test_collaborators_list_visibility() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client, OWNER)
        invite = _create_invite(client, itinerary["id"], OWNER)
        client.post(
            f"/api/v1/collab/{invite['token']}/join", headers={"X-Device-Id": EDITOR}
        )

        # 所有者可见：owner + editor
        listed = client.get(
            f"/api/v1/itineraries/{itinerary['id']}/collaborators",
            headers={"X-Device-Id": OWNER},
        )
        assert listed.status_code == 200
        members = listed.json()["members"]
        assert len(members) == 2
        by_role = {m["role"]: m for m in members}
        assert by_role["owner"]["device_id"] == OWNER
        assert by_role["owner"]["joined_at"] is None
        assert by_role["editor"]["device_id"] == EDITOR
        assert by_role["editor"]["joined_at"] is not None

        # 协作者可见；外人 403
        assert (
            client.get(
                f"/api/v1/itineraries/{itinerary['id']}/collaborators",
                headers={"X-Device-Id": EDITOR},
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/itineraries/{itinerary['id']}/collaborators",
                headers={"X-Device-Id": STRANGER},
            ).status_code
            == 403
        )


def test_history_shows_collaborated_itineraries_with_role() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client, OWNER)
        invite = _create_invite(client, itinerary["id"], OWNER)
        client.post(
            f"/api/v1/collab/{invite['token']}/join", headers={"X-Device-Id": EDITOR}
        )

        # 协作者历史列表包含该行程，role=editor
        editor_list = client.get(
            "/api/v1/itineraries", headers={"X-Device-Id": EDITOR}
        ).json()
        entry = next(item for item in editor_list if item["id"] == itinerary["id"])
        assert entry["role"] == "editor"

        # 所有者历史列表仍是 owner，且不重复
        owner_list = client.get(
            "/api/v1/itineraries", headers={"X-Device-Id": OWNER}
        ).json()
        owned = [item for item in owner_list if item["id"] == itinerary["id"]]
        assert len(owned) == 1
        assert owned[0]["role"] == "owner"

        # 无关设备看不到
        stranger_list = client.get(
            "/api/v1/itineraries", headers={"X-Device-Id": STRANGER}
        ).json()
        assert all(item["id"] != itinerary["id"] for item in stranger_list)


def test_leave_collab_revokes_edit_permission() -> None:
    with TestClient(app) as client:
        itinerary = _generate(client, OWNER)
        invite = _create_invite(client, itinerary["id"], OWNER)
        client.post(
            f"/api/v1/collab/{invite['token']}/join", headers={"X-Device-Id": EDITOR}
        )

        # 所有者不能退出自己的行程
        assert (
            client.delete(
                f"/api/v1/itineraries/{itinerary['id']}/collaborators/me",
                headers={"X-Device-Id": OWNER},
            ).status_code
            == 400
        )

        left = client.delete(
            f"/api/v1/itineraries/{itinerary['id']}/collaborators/me",
            headers={"X-Device-Id": EDITOR},
        )
        assert left.status_code == 200
        assert left.json()["removed"] is True

        # 幂等：再次退出 removed=False；编辑权限已回收
        again = client.delete(
            f"/api/v1/itineraries/{itinerary['id']}/collaborators/me",
            headers={"X-Device-Id": EDITOR},
        )
        assert again.json()["removed"] is False
        assert _remove_first_poi(client, itinerary, EDITOR).status_code == 403

        # 退出后历史列表不再出现
        editor_list = client.get(
            "/api/v1/itineraries", headers={"X-Device-Id": EDITOR}
        ).json()
        assert all(item["id"] != itinerary["id"] for item in editor_list)

        # 缺归属头 400
        assert (
            client.delete(
                f"/api/v1/itineraries/{itinerary['id']}/collaborators/me"
            ).status_code
            == 400
        )


def test_anonymous_itinerary_keeps_v1_open_editing() -> None:
    """回归：无归属行程（未带 X-Device-Id 生成）保持 v1 开放编辑行为。"""
    with TestClient(app) as client:
        itinerary = _generate(client)  # 无归属
        assert _remove_first_poi(client, itinerary, None).status_code == 200

        # 匿名行程成员列表为空
        listed = client.get(f"/api/v1/itineraries/{itinerary['id']}/collaborators")
        assert listed.status_code == 200
        assert listed.json()["members"] == []
