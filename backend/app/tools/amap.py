"""高德地图 Provider 实网实现（M2：真实接入，替换 FixtureMapProvider）。

通过 ``MapProvider`` 接口注入，业务层只认 ABC，本模块的 HTTP 客户端用 httpx 异步单例。
坐标系固定 GCJ-02，中国境内返回结果，境外抛 ``UnsupportedDestinationError``。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import settings
from app.tools.map_provider import (
    CoordinateSystem,
    MapProvider,
    POIResult,
    RouteResult,
    UnsupportedDestinationError,
)

logger = logging.getLogger(__name__)

_AMAP_BASE = "https://restapi.amap.com/v3"


class _AmapClient:
    """httpx 异步客户端单例，统一超时与错误处理。"""

    def __init__(self, api_key: str, timeout: float = 6.0) -> None:
        self.api_key = api_key
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": "travel-guide/0.1"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def get_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        params = {k: v for k, v in params.items() if v is not None}
        params["key"] = self.api_key
        url = f"{_AMAP_BASE}{path}"
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            logger.warning("高德请求失败 %s: %s", url, exc)
            raise
        data = response.json()
        if data.get("status") != "1":
            info = data.get("info", "unknown")
            logger.warning("高德返回异常 %s: %s", path, info)
            raise httpx.HTTPStatusError(
                f"Amap error: {info}", request=None, response=response  # type: ignore[arg-type]
            )
        return data

    async def get_bytes(self, path: str, params: dict[str, Any]) -> bytes:
        params = {k: v for k, v in params.items() if v is not None}
        params["key"] = self.api_key
        response = await self._client.get(f"{_AMAP_BASE}{path}", params=params)
        response.raise_for_status()
        return response.content


def _decode_polyline(encoded: str) -> list[tuple[float, float]]:
    """高德压缩折线解码（5 位数压缩编码）。

    高德返回的 polyline 是一串数字字符串，每 5 位数组表示一个坐标差（lat, lng 先后），
    经反向运算还原成 WGS84 经纬度（高德 GCJ-02 编码前的原始值）。
    但这里我们直接把解码出来的 lat/lng 作为 GCJ-02 坐标使用，因为高德返回本身就是 GCJ-02。
    """
    if not encoded:
        return []
    points: list[tuple[float, float]] = []
    lat = lng = 0.0
    try:
        for i in range(0, len(encoded), 2):
            dlat = _parse_int(encoded[i])
            dlng = _parse_int(encoded[i + 1])
            if dlat >= 4000000:
                break
            if dlng >= 4000000:
                break
            lat += dlat * 0.00001
            lng += dlng * 0.00001
            points.append((lng, lat))
    except (IndexError, ValueError):
        return []
    return points


def _parse_int(encoded: str) -> int:
    ret = 0
    shift = 0
    for c in encoded:
        v = ord(c) - 48  # '0' → 0
        ret |= (v & 0x1F) << shift
        shift += 5
    neg = ret & 1
    ret >>= 1
    return -ret if neg else ret


class AmapProvider(MapProvider):
    """高德 Web 服务 API 实网实现。

    自动降级：同一实例连续 ``_THRESHOLD`` 次 API 异常后，内部切到
    ``FixtureMapProvider``，让后续调用走离线种子数据。避免高德 QPS 限流
    或网络抖动导致生成全程失败。
    """

    coordinate_system: CoordinateSystem = "GCJ02"

    # 高德 types 参数取值：景区用中文类目名，住宿必须用 typecode（中文「酒店宾馆」会返回 0 条）
    _TYPECODE_MAP: dict[str, str] = {
        "attraction": "风景名胜",
        "food": "餐饮服务",
        "hotel": "100000",  # 住宿服务；「酒店宾馆」不是有效类目名
        "transit": "交通设施服务",
    }

    _THRESHOLD = 3  # 连续失败计数到该值时触发 fallback

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.client = _AmapClient(api_key)
        self._failures = 0
        self._fallback = False
        self._fixture = None  # 延迟初始化，避免循环导入
        logger.info("AmapProvider 初始化（实时高德）")

    @property
    def using_fallback(self) -> bool:
        return self._fallback

    def _record_success(self) -> None:
        if self._fallback:
            return
        self._failures = 0

    def _record_failure(self) -> None:
        if self._fallback:
            return
        self._failures += 1
        if self._failures >= self._THRESHOLD:
            # 触发一次即降级，后续不再递增
            self._fallback = True
            from app.services.fixtures import FixtureMapProvider

            self._fixture = FixtureMapProvider()
            logger.warning(
                "AmapProvider 连续 %d 次失败，降级至 FixtureMapProvider",
                self._THRESHOLD,
            )

    async def _maybe_fallback(self):
        if self._fixture is None:
            from app.services.fixtures import FixtureMapProvider

            self._fixture = FixtureMapProvider()

    # ----------------------------------------------------------------- geocode
    async def geocode(self, city: str) -> tuple[float, float, str]:
        if self._fallback:
            await self._maybe_fallback()
            assert self._fixture is not None
            return await self._fixture.geocode(city)
        try:
            data = await self.client.get_json(
                "/geocode/geo", {"address": city, "city": city}
            )
        except httpx.HTTPStatusError as exc:
            self._record_failure()
            raise UnsupportedDestinationError(
                f"当前 Provider 不支持目的地「{city}」"
            ) from exc
        self._record_success()
        geocodes = data.get("geocodes") or []
        if not geocodes:
            raise UnsupportedDestinationError(f"当前 Provider 不支持目的地「{city}」")
        first = geocodes[0]
        lng_s, lat_s = first["location"].split(",")
        lng, lat = float(lng_s), float(lat_s)
        if not self.is_destination_supported(lng, lat):
            raise UnsupportedDestinationError(
                f"当前 Provider 不支持境外目的地「{city}」"
            )
        adcode = first.get("adcode", "")
        return lng, lat, adcode

    # -------------------------------------------------------------- poi_search
    async def poi_search(
        self, keywords: str, city: str, types: str, page_size: int = 20
    ) -> list[POIResult]:
        if self._fallback:
            await self._maybe_fallback()
            assert self._fixture is not None
            return await self._fixture.poi_search(keywords, city, types, page_size)
        try:
            data = await self.client.get_json(
                "/place/text",
                {
                    "keywords": keywords,
                    "city": city,
                    "types": self._TYPECODE_MAP.get(types, ""),
                    "offset": min(page_size, 25),
                    "extensions": "all",
                },
            )
        except (httpx.HTTPError, httpx.HTTPStatusError) as exc:
            self._record_failure()
            logger.warning("poi_search 失败：%s，降级至 fixture", exc)
            return []
        self._record_success()
        return [self._poi_from_amap(p) for p in (data.get("pois") or [])]

    # ------------------------------------------------------------- poi_around
    async def poi_around(
        self, lng: float, lat: float, radius_m: int, keywords: str = ""
    ) -> list[POIResult]:
        if self._fallback:
            await self._maybe_fallback()
            assert self._fixture is not None
            return await self._fixture.poi_around(lng, lat, radius_m, keywords)
        try:
            data = await self.client.get_json(
                "/place/around",
                {
                    "location": f"{lng:.6f},{lat:.6f}",
                    "radius": min(radius_m, 50_000),
                    "keywords": keywords or None,
                    "extensions": "all",
                },
            )
        except (httpx.HTTPError, httpx.HTTPStatusError) as exc:
            self._record_failure()
            logger.warning("poi_around 失败：%s，返回空", exc)
            return []
        self._record_success()
        return [self._poi_from_amap(p) for p in (data.get("pois") or [])]

    # -------------------------------------------------------------- poi_detail
    async def poi_detail(self, poi_id: str, city: str) -> POIResult | None:
        if self._fallback:
            await self._maybe_fallback()
            assert self._fixture is not None
            return await self._fixture.poi_detail(poi_id, city)
        try:
            data = await self.client.get_json(
                "/place/detail", {"id": poi_id, "extensions": "all"}
            )
        except (httpx.HTTPError, httpx.HTTPStatusError) as exc:
            self._record_failure()
            logger.warning("poi_detail 失败：%s", exc)
            return None
        self._record_success()
        pois = data.get("pois") or []
        if not pois:
            return None
        return self._poi_from_amap(pois[0])

    # ---------------------------------------------------------------- route
    async def route(
        self,
        mode: str,
        from_lng: float,
        from_lat: float,
        to_lng: float,
        to_lat: float,
    ) -> RouteResult:
        if self._fallback:
            await self._maybe_fallback()
            assert self._fixture is not None
            return await self._fixture.route(
                mode, from_lng, from_lat, to_lng, to_lat
            )
        loc = f"{from_lng:.6f},{from_lat:.6f}"
        dst = f"{to_lng:.6f},{to_lat:.6f}"

        path: str | None = None
        if mode in ("driving", "taxi", "mixed"):
            path = "/direction/driving"
        elif mode == "walk":
            path = "/direction/walking"
        elif mode == "transit":
            path = "/direction/transit"

        data: dict[str, Any] | None = None
        if path is not None:
            try:
                data = await self.client.get_json(path, {"origin": loc, "destination": dst})
                self._record_success()
            except (httpx.HTTPError, httpx.HTTPStatusError) as exc:
                # 路由失败只影响本条路线（下面用球面估算兜底），不计入全局降级计数：
                # 部分 Key 未开通公交/驾车权限，不应因此把 POI 检索也降级为假数据
                logger.info("高德路由 %s 失败，改用球面估算：%s", path, exc)

        if data is None:
            return self._fallback_route(mode, from_lng, from_lat, to_lng, to_lat)

        paths = (data.get("route") or {}).get("paths") or []
        if not paths:
            return self._fallback_route(mode, from_lng, from_lat, to_lng, to_lat)

        path_obj = paths[0]
        distance_m = int(float(path_obj.get("distance", 0)))
        duration_raw = path_obj.get("duration")
        duration_min = int(float(duration_raw)) // 60 if duration_raw is not None else 0
        polyline = _decode_polyline(path_obj.get("polyline", ""))
        if not polyline:
            polyline = [(from_lng, from_lat), (to_lng, to_lat)]
        return RouteResult(
            distance_m=max(distance_m, 1),
            duration_min=max(duration_min, 1),
            polyline=polyline,
        )

    def _fallback_route(
        self, mode: str, from_lng: float, from_lat: float, to_lng: float, to_lat: float
    ) -> RouteResult:
        """高德某接口不可用时的球面估算兜底（与 FixtureMapProvider 一致）。"""
        from app.services.fixtures import haversine_m

        DETOUR = {"walk": 1.15, "transit": 1.25, "driving": 1.35, "taxi": 1.30, "mixed": 1.35}
        SPEED = {"walk": 4.5, "transit": 18.0, "driving": 30.0, "taxi": 28.0, "mixed": 30.0}
        OVERHEAD = {"walk": 0, "transit": 8, "driving": 3, "taxi": 5, "mixed": 3}
        detour = DETOUR.get(mode, 1.3)
        speed = SPEED.get(mode, 30.0)
        overhead = OVERHEAD.get(mode, 3)

        straight = haversine_m(from_lng, from_lat, to_lng, to_lat)
        distance_m = int(round(straight * detour))
        minutes = int(round((distance_m / 1000) / speed * 60)) + overhead
        polyline = [(from_lng, from_lat), (to_lng, to_lat)]
        return RouteResult(
            distance_m=distance_m, duration_min=max(minutes, 1), polyline=polyline
        )

    # --------------------------------------------------------- static_map_bytes
    async def static_map_bytes(
        self,
        width: int,
        height: int,
        markers: list[tuple[float, float, str]],
        polylines: list[list[tuple[float, float]]],
    ) -> bytes:
        """高德静态图。仅用于 ``AmapProvider`` 占位，实际导出走 ``services/static_map.fetch_amap_png``
        独立封装（带 itinerary 上下文的 markers/paths 拼装）。"""
        marker_str = ";".join(f"mid,0x2563eb:{lng:.6f},{lat:.6f}" for lng, lat, _ in markers[:30])
        path_strs = []
        for color_index, coords in enumerate(polylines[:10]):
            c = ["0x4f46e5", "0x0891b2", "0xea580c", "0x16a34a", "0xdb2777"][color_index % 5]
            path_strs.append(
                f"4,{c},0.8,,:;" + ";".join(f"{lng:.6f},{lat:.6f}" for lng, lat in coords)
            )
        return await self.client.get_bytes(
            "/staticmap",
            {
                "zoom": "auto",
                "size": f"{width}*{height}",
                "scale": "2",
                "markers": marker_str or None,
                "paths": ";".join(path_strs) or None,
            },
        )

    # ------------------------------------------------- is_destination_supported
    def is_destination_supported(self, lng: float, lat: float) -> bool:
        return 73.5 <= lng <= 135 and 18 <= lat <= 54

    # ------------------------------------------------------------------ helpers
    def _poi_from_amap(self, amap: dict[str, Any]) -> POIResult:
        # 高德返回的 address 字段有时带 adcode，用 name 直接取即可
        lng, lat = 0.0, 0.0
        location = amap.get("location", "")
        if "," in location:
            lng, lat = map(float, location.split(",", 1))
        typecode = amap.get("type", "")
        biz_ext = amap.get("biz_ext") or {}
        rating = None
        if "rating" in biz_ext:
            try:
                rating = float(biz_ext["rating"])
            except (TypeError, ValueError):
                pass
        tag = self._classify_type(typecode)
        return POIResult(
            poi_id=amap.get("id", ""),
            name=amap.get("name", ""),
            type=tag,
            lng=lng,
            lat=lat,
            rating=rating,
            cost=None,  # 高德基础版 API 不返回价格，门票价走 TicketPriceService
            address=amap.get("address") or None,
            # 保留完整 typecode（如「住宿服务;宾馆酒店;四星级宾馆」），
            # 供住宿档位匹配（四星级/青年旅舍）与兴趣标签打分使用
            tags=(typecode,) if typecode else (),
            open_time=None,
            duration_min=None,
        )

    @staticmethod
    def _classify_type(typecode: str) -> str:
        """把高德 typecode（如「风景名胜;公园广场」）映射成业务层 type。

        高德可能返回多类目（用 ``|`` 分隔，如「餐饮服务;中餐厅|住宿服务;宾馆酒店」），
        按**首个类目**判定主类型，避免混合类目被后面的关键词抢走。
        """
        primary = typecode.split("|", 1)[0]
        if "住宿" in primary or "酒店" in primary or "宾馆" in primary:
            return "hotel"
        if "餐饮" in primary:
            return "food"
        if "交通" in primary:
            return "transit"
        return "attraction"
