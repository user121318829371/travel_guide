"""pytest 公共夹具：每个用例使用独立临时 SQLite，避免污染 dev.db。

测试默认关闭限流（``RATE_LIMIT_ENABLED=false``），限流用例自行打开并重置窗口；
同时固定使用 fixture 地图数据、关闭 Unsplash，避免用例依赖外网与 API 配额。
这些环境变量必须在导入 ``app`` 之前设置，因为 ``settings`` 在模块导入时实例化。
"""

from __future__ import annotations

import asyncio
import os

os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["MAP_PROVIDER"] = "fixture"
os.environ["UNSPLASH_ACCESS_KEY"] = ""

import pytest

from app.api import deps
from app.core import database


@pytest.fixture(autouse=True)
def temp_database(tmp_path):
    database.configure(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    asyncio.run(database.init_db())
    yield
    asyncio.run(database.dispose_db())


@pytest.fixture(autouse=True)
def reset_limits():
    deps.generate_limiter.reset()
    deps.query_limiter.reset()
    deps.sse_gate.reset()
    yield
