"""内存版后台任务与 SSE 事件总线。

M1 不引入 Redis：任务状态、事件缓冲、订阅队列都放进程内。
接口形状与文档 4.3 一致，M2 换 Redis Pub/Sub 时只需替换本模块实现。

**SSE 重放**：``stream()`` 先把已产出事件回放给新订阅者，再接实时队列，
因此「POST 之后才连 SSE」不会丢阶段事件；``done`` / ``error`` 是终止事件。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from app import schemas
from app.core.metrics import metrics
from app.services.orchestrator import GenerationError, Orchestrator


@dataclass
class TaskState:
    task_id: str
    itinerary_id: str
    device_id: str | None = None
    events: list[schemas.SSEEvent] = field(default_factory=list)
    subscribers: list[asyncio.Queue[schemas.SSEEvent]] = field(default_factory=list)
    finished: bool = False
    task: asyncio.Task[None] | None = None


class TaskRegistry:
    def __init__(self, orchestrator: Orchestrator, max_concurrent: int = 20) -> None:
        self._orchestrator = orchestrator
        self._tasks: dict[str, TaskState] = {}
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._background: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ submit
    def create(
        self, request: schemas.TravelRequest, device_id: str | None = None
    ) -> schemas.TaskAccepted:
        task_id = f"tsk_{uuid4().hex[:16]}"
        itinerary_id = f"itn_{uuid4().hex[:16]}"
        state = TaskState(task_id=task_id, itinerary_id=itinerary_id, device_id=device_id)
        self._tasks[task_id] = state

        task = asyncio.create_task(self._run(state, request))
        state.task = task
        self._background.add(task)
        task.add_done_callback(self._background.discard)

        return schemas.TaskAccepted(
            task_id=task_id,
            itinerary_id=itinerary_id,
            stream_url=f"/api/v1/itineraries/{task_id}/stream",
        )

    def get(self, task_id: str) -> TaskState | None:
        return self._tasks.get(task_id)

    # ------------------------------------------------------------------ runner
    async def _run(self, state: TaskState, request: schemas.TravelRequest) -> None:
        metrics.gauge_inc("generation_tasks_active")
        try:
            async with self._semaphore:
                itinerary = await self._orchestrator.generate(
                    request,
                    itinerary_id=state.itinerary_id,
                    emit=self._make_emitter(state),
                    device_id=state.device_id,
                )
            self._publish(
                state,
                "done",
                {
                    "itinerary_id": state.itinerary_id,
                    "itinerary": itinerary.model_dump(mode="json"),
                },
            )
            metrics.inc("generation_tasks_total", {"status": "done"})
        except GenerationError as exc:
            metrics.inc("generation_tasks_total", {"status": "error", "code": exc.code})
            metrics.alert_generation_failure(state.task_id, exc.code)
            self._publish(
                state,
                "error",
                {"code": exc.code, "message": exc.message, "retryable": exc.retryable},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — 兜底异常必须转成 error 事件
            metrics.inc("generation_tasks_total", {"status": "error", "code": "INTERNAL_ERROR"})
            metrics.alert_generation_failure(state.task_id, "INTERNAL_ERROR")
            self._publish(
                state,
                "error",
                {"code": "INTERNAL_ERROR", "message": str(exc), "retryable": True},
            )
        finally:
            metrics.gauge_dec("generation_tasks_active")
            state.finished = True

    def _make_emitter(self, state: TaskState) -> Any:
        async def emit(event: str, data: dict[str, Any]) -> None:
            self._publish(state, event, data)

        return emit

    def _publish(self, state: TaskState, event: str, data: dict[str, Any]) -> None:
        payload = schemas.SSEEvent(event=event, data=data)  # type: ignore[arg-type]
        state.events.append(payload)
        for queue in list(state.subscribers):
            queue.put_nowait(payload)

    # ------------------------------------------------------------------ stream
    async def stream(self, task_id: str) -> AsyncIterator[schemas.SSEEvent]:
        state = self._tasks.get(task_id)
        if state is None:
            raise KeyError(task_id)

        queue: asyncio.Queue[schemas.SSEEvent] = asyncio.Queue()
        snapshot = list(state.events)
        finish_after_snapshot = state.finished

        for event in snapshot:
            yield event
        if finish_after_snapshot:
            return

        state.subscribers.append(queue)
        try:
            while True:
                event = await queue.get()
                yield event
                if event.event in ("done", "error"):
                    return
        finally:
            if queue in state.subscribers:
                state.subscribers.remove(queue)

    # ----------------------------------------------------------------- shutdown
    async def shutdown(self) -> None:
        for state in self._tasks.values():
            if state.task and not state.task.done():
                state.task.cancel()
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)
