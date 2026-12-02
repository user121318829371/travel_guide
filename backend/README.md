# Travel Guide API

智能旅行规划助手后端（FastAPI）。接口契约定义在 `app/schemas/`，地图能力通过
`app/tools/map_provider.py` 的 `MapProvider` 抽象接入（v1 实现为高德）。

## 本地启动

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

- 健康检查：<http://localhost:8000/healthz>
- 接口文档：<http://localhost:8000/docs>

## 契约同步

```bash
python scripts/export_openapi.py        # 生成 frontend/src/api/openapi.json
cd ../frontend && npm run gen-types     # 生成 src/types/api.d.ts
```

## 测试

```bash
pytest -q
```
