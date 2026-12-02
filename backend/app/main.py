"""FastAPI 入口。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import get_llm, get_photo_service, get_provider, get_repository
from app.api.v1.router import router as v1_router
from app.core import database
from app.core.config import settings
from app.core.metrics import MetricsMiddleware
from app.services.orchestrator import Orchestrator
from app.workers.tasks import TaskRegistry


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时建表并装配任务注册表；关闭时取消未完成生成任务。"""
    await database.init_db()
    app.state.registry = TaskRegistry(
        Orchestrator(
            get_provider(), get_repository(), get_llm(), photos=get_photo_service()
        ),
        max_concurrent=settings.MAX_CONCURRENT_GENERATE,
    )
    yield
    await app.state.registry.shutdown()
    await database.dispose_db()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Travel Guide API",
        version=settings.APP_VERSION,
        description="智能旅行规划助手 — 后端 API（v1.0 开发文档见仓库根目录）",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # 纯 ASGI 中间件：记录请求数/时延/状态码，不影响 SSE 流式输出
    app.add_middleware(MetricsMiddleware)

    app.include_router(v1_router)

    @app.get("/healthz", tags=["meta"])
    async def _root_healthz():
        # 根层保留一条直链，绕过 /api/v1 前缀，方便反向代理直接探测
        from app.api.v1.router import healthz
        return await healthz()

    return app


app = create_app()
