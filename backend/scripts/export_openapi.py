"""导出 FastAPI OpenAPI schema，供前端 openapi-typescript 消费。

用法::

    cd backend
    python scripts/export_openapi.py

产物输出到 ``frontend/src/api/openapi.json``，M0 先手动执行一次，
后续接入 pre-commit 或 CI 自动生成。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 确保能 import app
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.main import app  # noqa: E402


def main() -> None:
    schema = app.openapi()

    out = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "openapi.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OpenAPI schema → {out}  ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
