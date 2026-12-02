"""生成前端 TypeScript 类型（消费后端 openapi.json）。

依赖：``npm i -D openapi-typescript`` （在 frontend/ 下）。

用法::

    cd backend && python scripts/export_openapi.py   # 先导出 openapi.json
    cd frontend && npm run gen-types                 # 再生成 TS 类型

约定：schemas 是唯一契约来源。改 schema → 跑 export → 跑 gen-types → 提交。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> None:
    here = Path(__file__).resolve().parents[2]  # repo root
    openapi_json = here / "frontend" / "src" / "api" / "openapi.json"
    out = here / "frontend" / "src" / "types" / "api.d.ts"

    if not openapi_json.exists():
        print(f"[ERROR] 找不到 {openapi_json}，请先跑：python scripts/export_openapi.py")
        sys.exit(1)

    cmd = [
        "npx",
        "openapi-typescript",
        str(openapi_json),
        "-o",
        str(out),
    ]
    print(" ".join(cmd))
    result = subprocess.run(cmd, cwd=here / "frontend")
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
