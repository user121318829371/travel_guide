"""静态地图（导出专用，开发文档 10.3 / 4.2）。

优先代理高德静态地图（返回 PNG 字节流）；未配置真实高德 Key 时，用行程数据
在服务端渲染等价信息的 SVG（底图 + 分天路线 + 编号点位），保证离线也能导出。

前端导出稿通过 ``<img src="/api/v1/itineraries/{id}/static-map">`` 使用该结果，
避免 Canvas 跨域污染与中文乱码。
"""

from __future__ import annotations

import logging
from typing import Iterable

import httpx

from app import schemas
from app.core.config import settings

logger = logging.getLogger(__name__)

DAY_COLORS = ["#4f46e5", "#0891b2", "#ea580c", "#16a34a", "#db2777", "#7c3aed", "#0d9488"]
TYPE_COLORS = {
    "attraction": "#2563eb",
    "food": "#ea580c",
    "hotel": "#7c3aed",
    "transit": "#64748b",
}
AMAP_COLORS = {
    "attraction": "0x2563eb",
    "food": "0xea580c",
    "hotel": "0x7c3aed",
    "transit": "0x64748b",
}
AMAP_DAY_COLORS = ["0x4f46e5", "0x0891b2", "0xea580c", "0x16a34a", "0xdb2777", "0x7c3aed", "0x0d9488"]

_PADDING = 46


def _visible_days(
    itinerary: schemas.Itinerary, day_index: int | None
) -> Iterable[tuple[int, schemas.DayPlan]]:
    for day in itinerary.days:
        if day_index is not None and day.day_index != day_index:
            continue
        yield day.day_index, day


def _points(itinerary: schemas.Itinerary, day_index: int | None) -> list[dict]:
    result: list[dict] = []
    for index, day in _visible_days(itinerary, day_index):
        order = 0
        for item in day.items:
            if item.poi is None:
                continue
            order += 1
            result.append(
                {
                    "day_index": index,
                    "order": order,
                    "type": item.type,
                    "lng": item.poi.lng,
                    "lat": item.poi.lat,
                }
            )
    return result


def _projector(points: list[dict], width: int, height: int):
    if points:
        lngs = [point["lng"] for point in points]
        lats = [point["lat"] for point in points]
        span_lng = max(max(lngs) - min(lngs), 0.012)
        span_lat = max(max(lats) - min(lats), 0.009)
        center_lng = (max(lngs) + min(lngs)) / 2
        center_lat = (max(lats) + min(lats)) / 2
        min_lng, max_lng = center_lng - span_lng / 2, center_lng + span_lng / 2
        min_lat, max_lat = center_lat - span_lat / 2, center_lat + span_lat / 2
    else:
        min_lng, max_lng, min_lat, max_lat = 104.0, 104.15, 30.6, 30.72

    avail_w = width - _PADDING * 2
    avail_h = height - _PADDING * 2
    scale = min(avail_w / (max_lng - min_lng), avail_h / (max_lat - min_lat))
    offset_x = (width - (max_lng - min_lng) * scale) / 2
    offset_y = (height - (max_lat - min_lat) * scale) / 2

    def project(lng: float, lat: float) -> tuple[float, float]:
        return (
            offset_x + (lng - min_lng) * scale,
            height - (offset_y + (lat - min_lat) * scale),
        )

    return project


def _routes(itinerary: schemas.Itinerary, day_index: int | None) -> list[dict]:
    routes: list[dict] = []
    for index, day in _visible_days(itinerary, day_index):
        for item in day.items:
            leg = item.route_from_prev
            if item.poi is None or leg is None or len(leg.polyline) < 2:
                continue
            routes.append(
                {
                    "day_index": index,
                    "coords": leg.polyline,
                    "color": DAY_COLORS[index % len(DAY_COLORS)],
                }
            )
    return routes


def render_svg(
    itinerary: schemas.Itinerary,
    width: int = 750,
    height: int = 420,
    day_index: int | None = None,
) -> str:
    """把行程渲染成可直接用于导出稿的 SVG（离线兜底）。"""
    points = _points(itinerary, day_index)
    project = _projector(points, width, height)
    routes = _routes(itinerary, day_index)

    paths: list[str] = []
    for route in routes:
        coords = route["coords"]
        d = " ".join(
            f"{'M' if i == 0 else 'L'}{project(lng, lat)[0]:.1f},{project(lng, lat)[1]:.1f}"
            for i, (lng, lat) in enumerate(coords)
        )
        paths.append(
            f'<path d="{d}" fill="none" stroke="{route["color"]}" stroke-width="3.4" '
            f'stroke-linecap="round" stroke-opacity="0.85"/>'
        )

    markers: list[str] = []
    for point in points:
        x, y = project(point["lng"], point["lat"])
        color = TYPE_COLORS.get(point["type"], TYPE_COLORS["attraction"])
        markers.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="12.5" fill="{color}" '
            f'stroke="#ffffff" stroke-width="2"/>'
            f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle" fill="#ffffff" '
            f'font-size="11" font-weight="600" font-family="system-ui, -apple-system, sans-serif">'
            f"{point['order']}</text>"
        )

    # 图例：类型 + 当天路线色
    legend_items: list[str] = []
    legend_y = height - 22
    legend_x = 16
    for key, label in (("attraction", "景点"), ("food", "餐饮"), ("hotel", "住宿")):
        legend_items.append(
            f'<circle cx="{legend_x}" cy="{legend_y - 5}" r="5" fill="{TYPE_COLORS[key]}"/>'
            f'<text x="{legend_x + 9}" y="{legend_y}" fill="#475569" font-size="11" '
            f'font-family="system-ui, -apple-system, sans-serif">{label}</text>'
        )
        legend_x += 44

    for index, _day in _visible_days(itinerary, day_index):
        legend_items.append(
            f'<rect x="{legend_x}" y="{legend_y - 8}" width="16" height="3" rx="1.5" '
            f'fill="{DAY_COLORS[index % len(DAY_COLORS)]}"/>'
            f'<text x="{legend_x + 20}" y="{legend_y}" fill="#475569" font-size="11" '
            f'font-family="system-ui, -apple-system, sans-serif">D{index + 1}</text>'
        )
        legend_x += 38

    empty = ""
    if not points:
        empty = (
            f'<text x="{width / 2}" y="{height / 2}" text-anchor="middle" fill="#94a3b8" '
            f'font-size="14" font-family="system-ui, -apple-system, sans-serif">暂无地图数据</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#f8fafc"/>
      <stop offset="100%" stop-color="#eef2f7"/>
    </linearGradient>
    <pattern id="grid" width="42" height="42" patternUnits="userSpaceOnUse">
      <path d="M42 0H0V42" fill="none" stroke="#e2e8f0" stroke-width="1"/>
    </pattern>
  </defs>
  <rect width="100%" height="100%" fill="url(#bg)"/>
  <rect width="100%" height="100%" fill="url(#grid)"/>
  {''.join(paths)}
  {''.join(markers)}
  <text x="{width - 14}" y="22" text-anchor="end" fill="#94a3b8" font-size="11"
    font-family="system-ui, -apple-system, sans-serif">行程示意图</text>
  {''.join(legend_items)}
  {empty}
</svg>'''


def _amap_marker_label(order: int) -> str:
    if 1 <= order <= 9:
        return str(order)
    if order <= 35:
        return chr(ord("A") + order - 10)
    return ""


def build_amap_params(
    itinerary: schemas.Itinerary, width: int, height: int, day_index: int | None
) -> dict[str, str]:
    markers: list[str] = []
    for index, day in _visible_days(itinerary, day_index):
        order = 0
        for item in day.items:
            if item.poi is None:
                continue
            order += 1
            color = AMAP_COLORS.get(item.type, AMAP_COLORS["attraction"])
            label = _amap_marker_label(order)
            prefix = f"mid,{color}"
            if label:
                prefix += f",{label}"
            markers.append(f"{prefix}:{item.poi.lng:.6f},{item.poi.lat:.6f}")

    paths: list[str] = []
    for index, day in _visible_days(itinerary, day_index):
        color = AMAP_DAY_COLORS[index % len(AMAP_DAY_COLORS)]
        for item in day.items:
            leg = item.route_from_prev
            if item.poi is None or leg is None or len(leg.polyline) < 2:
                continue
            coords = ";".join(f"{lng:.6f},{lat:.6f}" for lng, lat in leg.polyline)
            paths.append(f"4,{color},0.8,,:{coords}")

    params: dict[str, str] = {
        "key": settings.AMAP_WEB_KEY,
        "zoom": "auto",
        "size": f"{width}*{height}",
        "scale": "2",
    }
    if markers:
        params["markers"] = ";".join(markers[:60])
    if paths:
        params["paths"] = ";".join(paths[:20])
    return params


async def fetch_amap_png(
    itinerary: schemas.Itinerary, width: int, height: int, day_index: int | None
) -> bytes | None:
    """真实高德 Key 可用时返回 PNG；否则返回 None 落到 SVG 兜底。"""
    key = settings.AMAP_WEB_KEY or ""
    if settings.MAP_PROVIDER != "amap" or not key or key.startswith("dev-"):
        return None

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            response = await client.get(
                settings.AMAP_STATIC_MAP_URL,
                params=build_amap_params(itinerary, width, height, day_index),
            )
        content_type = response.headers.get("content-type", "")
        if response.status_code == 200 and content_type.startswith("image"):
            return response.content
        logger.warning("高德静态地图返回异常：status=%s type=%s", response.status_code, content_type)
    except httpx.HTTPError as exc:
        logger.warning("高德静态地图请求失败，降级 SVG：%s", exc)
    return None
