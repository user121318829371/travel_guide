"""M0 闭环验证：/healthz 可访问、响应符合 schema。

后端装好依赖后跑：pytest tests/test_health.py -q
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import HealthResponse


def test_healthz_root() -> None:
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    parsed = HealthResponse.model_validate(data)
    assert parsed.status == "ok"
    assert parsed.version


def test_healthz_v1() -> None:
    client = TestClient(app)
    resp = client.get("/api/v1/healthz")
    assert resp.status_code == 200


def test_openapi_served() -> None:
    client = TestClient(app)
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    body = resp.json()
    assert "paths" in body
    assert "/healthz" in body["paths"]
