"""门票参考价服务（v2 排期项，开发文档 13 节）。

合规口径：
- 只提供「参考价 + 快照时间 + 官方跳转链接」，**绝不承诺实付价格**；
- 价格快照缓存 15 分钟（``TICKET_PRICE_TTL_SECONDS``），过期后重新拉取；
- 来源抽象为 ``TicketPriceProvider``：dev 用确定性 Fixture 模拟 OTA 报价，
  生产接景区官方/OTA 单点接口时只需新增实现类（同 ADR-004 的供应商级隔离）。

缓存用进程内字典即可（与 TaskRegistry 同级），重启后重新拉取不破坏语义。
"""

from __future__ import annotations

import hashlib
import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from decimal import Decimal

from app import schemas
from app.core.config import settings

DISCLAIMER = "门票为参考价演示数据，实际票价与库存请以景区官方渠道为准"


class TicketPriceProvider(ABC):
    """门票价格来源统一接口。"""

    source: str

    @abstractmethod
    async def fetch_price(self, poi: schemas.POI) -> Decimal | None:
        """拉取单个 POI 的单人门票参考价；免费或未接入返回 None。"""

    @abstractmethod
    def booking_url(self, poi: schemas.POI) -> str:
        """官方预订页跳转链接。"""


class FixtureTicketPriceProvider(TicketPriceProvider):
    """离线开发用：按 poi_id + 15 分钟桶做确定性伪实时报价。

    价格在基准价（``poi.ticket_price``）±10% 内随时间桶波动，既保证测试可复现，
    又能演示「快照会过期、刷新会变价」的交互。
    """

    source = "fixture-ota"

    async def fetch_price(self, poi: schemas.POI) -> Decimal | None:
        base = poi.ticket_price or Decimal("0")
        if base <= 0:
            return None  # 免费景点不出参考价
        bucket = int(time.time()) // settings.TICKET_PRICE_TTL_SECONDS
        digest = hashlib.md5(f"{poi.poi_id}:{bucket}".encode()).hexdigest()
        jitter = (int(digest[:8], 16) % 21 - 10) / 100  # [-10%, +10%]
        return (base * (1 + Decimal(str(jitter)))).quantize(Decimal("0.01"))

    def booking_url(self, poi: schemas.POI) -> str:
        # 未接入真实 OTA 前跳转高德 POI 详情页：真实可打开，含地址/电话/地图，
        # 方便用户自行核实票价（演示域名 booking.example.com 打不开，已弃用）
        return f"https://www.amap.com/place/{poi.poi_id}"


class TicketPriceService:
    """快照缓存 + 按行程组装响应。"""

    def __init__(self, provider: TicketPriceProvider) -> None:
        self._provider = provider
        self._cache: dict[str, tuple[Decimal, str, float]] = {}  # poi_id -> (price, fetched_at, ts)

    @property
    def ttl(self) -> int:
        return settings.TICKET_PRICE_TTL_SECONDS

    async def get_prices(
        self, itinerary: schemas.Itinerary, refresh: bool = False
    ) -> schemas.TicketPriceResponse:
        now = time.time()
        snapshots: list[schemas.TicketPriceSnapshot] = []
        seen: set[str] = set()

        for day in itinerary.days:
            for item in day.items:
                if item.type != "attraction" or item.poi is None:
                    continue
                poi = item.poi
                if poi.poi_id in seen:
                    continue
                seen.add(poi.poi_id)

                cached = self._cache.get(poi.poi_id)
                if refresh or cached is None or now - cached[2] >= self.ttl:
                    price = await self._provider.fetch_price(poi)
                    if price is None:
                        self._cache.pop(poi.poi_id, None)
                        continue
                    fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
                    self._cache[poi.poi_id] = (price, fetched_at, now)
                    fresh = True
                else:
                    price, fetched_at = cached[0], cached[1]
                    fresh = False

                snapshots.append(
                    schemas.TicketPriceSnapshot(
                        item_id=item.item_id,
                        poi_id=poi.poi_id,
                        title=item.title,
                        reference_price=price,
                        fetched_at=fetched_at,
                        source=self._provider.source,
                        booking_url=self._provider.booking_url(poi),
                        fresh=fresh,
                    )
                )

        return schemas.TicketPriceResponse(
            items=snapshots,
            cache_ttl_seconds=self.ttl,
            disclaimer=DISCLAIMER,
        )
