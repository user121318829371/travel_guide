"""进程内指标与告警（M4 监控，开发文档 11.2）。

v1 单实例，直接用内存计数器 + Prometheus 文本格式暴露 ``/metrics``；
多实例部署时可替换为 prometheus_client 或接入 APM，接口形状不变。

告警策略（最小可用）：
- 连续 5xx 达到 ``ALERT_5XX_THRESHOLD`` 输出 ERROR 日志；
- 生成任务失败立即输出 ERROR 日志（含 task/错误码）。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict

from app.core.config import settings

logger = logging.getLogger(__name__)

# 直方图桶（秒）
_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0)


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, defaultdict[tuple[tuple[str, str], ...], float]] = {}
        self._gauge: dict[str, float] = {}
        self._bucket_counts: dict[str, list[int]] = {}
        self._sum: dict[str, float] = {}
        self._count: dict[str, int] = {}
        self._consecutive_5xx = 0

    # ------------------------------------------------------------------ write
    def inc(self, name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            self._counters.setdefault(name, defaultdict(float))[key] += value

    def gauge_inc(self, name: str, delta: float = 1.0) -> None:
        with self._lock:
            self._gauge[name] = self._gauge.get(name, 0.0) + delta

    def gauge_dec(self, name: str, delta: float = 1.0) -> None:
        self.gauge_inc(name, -delta)

    def observe(self, name: str, seconds: float) -> None:
        with self._lock:
            buckets = self._bucket_counts.setdefault(name, [0] * len(_BUCKETS))
            for index, bound in enumerate(_BUCKETS):
                if seconds <= bound:
                    buckets[index] += 1
            self._sum[name] = self._sum.get(name, 0.0) + seconds
            self._count[name] = self._count.get(name, 0) + 1

    def record_status(self, status: int) -> None:
        """记录状态码并做连续 5xx 告警。"""
        with self._lock:
            if status >= 500:
                self._consecutive_5xx += 1
                threshold = settings.ALERT_5XX_THRESHOLD
            else:
                self._consecutive_5xx = 0
                threshold = 0

        if threshold and self._consecutive_5xx >= threshold:
            logger.error(
                "ALERT http_5xx_streak=%s threshold=%s — 连续 5xx，请检查依赖与日志",
                self._consecutive_5xx,
                threshold,
            )
            with self._lock:
                self._consecutive_5xx = 0

    def alert_generation_failure(self, task_id: str, code: str) -> None:
        logger.error("ALERT generation_failed task_id=%s code=%s", task_id, code)

    # ------------------------------------------------------------------ read
    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return {
                "http_5xx_streak": self._consecutive_5xx,
                "sse_connections_active": self._gauge.get("sse_connections_active", 0.0),
            }

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauge.clear()
            self._bucket_counts.clear()
            self._sum.clear()
            self._count.clear()
            self._consecutive_5xx = 0

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            for name, series in sorted(self._counters.items()):
                lines.append(f"# TYPE {name} counter")
                for labels, value in sorted(series.items()):
                    label_text = "{" + ",".join(f'{key}="{_escape(value)}"' for key, value in labels) + "}" if labels else ""
                    lines.append(f"{name}{label_text} {_number(value)}")

            for name, buckets in sorted(self._bucket_counts.items()):
                lines.append(f"# TYPE {name} histogram")
                for index, bound in enumerate(_BUCKETS):
                    lines.append(f'{name}_bucket{{le="{bound}"}} {buckets[index]}')
                lines.append(f'{name}_bucket{{le="+Inf"}} {self._count.get(name, 0)}')
                lines.append(f"{name}_sum {_number(self._sum.get(name, 0.0))}")
                lines.append(f"{name}_count {self._count.get(name, 0)}")

            lines.append("# TYPE sse_connections_active gauge")
            lines.append(f"sse_connections_active {_number(self._gauge.get('sse_connections_active', 0.0))}")

            for name, value in sorted(self._gauge.items()):
                if name == "sse_connections_active":
                    continue
                lines.append(f"# TYPE {name} gauge")
                lines.append(f"{name} {_number(value)}")

        return "\n".join(lines) + "\n"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _number(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


class MetricsMiddleware:
    """纯 ASGI 中间件（不用 BaseHTTPMiddleware，避免影响 SSE 流式输出）。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message.get("status", 500)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            path = getattr(route, "path", scope.get("path", "-"))
            metrics.inc(
                "http_requests_total",
                {"method": scope.get("method", "-"), "path": path, "status": str(status_code)},
            )
            metrics.observe("http_request_duration_seconds", time.perf_counter() - start)
            metrics.record_status(status_code)


metrics = MetricsRegistry()
