"""Unsplash 配图 Provider（v2）：只用于景点配图，不参与地图。

合规要求（开发文档 8.3 / 1.3）：
- 每张图必须保留作者署名与落地页链接（``photo_credit`` 同时包含两者）；
- 图片走 ``urls.regular`` 热链，不下载转存；
- 检索词优先英文（Unsplash 中文召回差）；
- 结果按 query 做进程内 TTL 缓存，降低配额消耗。

无有效 Key 时 ``enabled=False``，所有调用返回 None，业务链路按「无配图」降级。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

_UNSPLASH_BASE = "https://api.unsplash.com"
_PLACEHOLDER_KEYS = {"", "dev-unsplash-key"}

# Unsplash 要求的 UTM 参数（署名链接带上后计入统计，属于 API 使用条款要求）
_UTM = "?utm_source=travel_guide&utm_medium=referral"


@dataclass(frozen=True)
class PhotoResult:
    photo_id: str
    url: str
    credit_text: str
    credit_link: str
    color: str | None = None


class UnsplashProvider:
    """Unsplash ``/search/photos`` 封装（带进程内 TTL 缓存）。"""

    def __init__(self, access_key: str, ttl_seconds: int = 86_400, timeout: float = 5.0) -> None:
        self.enabled = access_key not in _PLACEHOLDER_KEYS
        self._key = access_key
        self._ttl = ttl_seconds
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": "travel-guide/0.1", "Accept-Version": "v1"},
        )
        # query -> (photos, fetched_ts)
        self._cache: dict[str, tuple[list[PhotoResult], float]] = {}
        if not self.enabled:
            logger.info("Unsplash 未配置有效 Access Key，配图功能关闭")

    async def close(self) -> None:
        await self._client.aclose()

    async def search_photos(
        self, query: str, per_page: int = 6, orientation: str = "landscape"
    ) -> list[PhotoResult]:
        """按英文关键词检索，返回多张图供不同景点分配，避免重复。"""
        if not self.enabled or not query.strip():
            return []

        cache_key = f"{query.strip().lower()}|{per_page}|{orientation}"
        cached = self._cache.get(cache_key)
        now = time.monotonic()
        if cached is not None and now - cached[1] < self._ttl:
            return cached[0]

        try:
            response = await self._client.get(
                f"{_UNSPLASH_BASE}/search/photos",
                params={
                    "query": query.strip(),
                    "per_page": min(per_page, 30),
                    "orientation": orientation,
                    "client_id": self._key,
                },
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Unsplash 检索失败（%s）：%s", query, exc)
            return []

        photos = [
            self._parse(item)
            for item in (payload.get("results") or [])
            if isinstance(item, dict)
        ]
        photos = [p for p in photos if p is not None]
        self._cache[cache_key] = (photos, now)
        return photos

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _parse(item: dict) -> PhotoResult | None:
        urls = item.get("urls") or {}
        url = urls.get("regular") or urls.get("small")
        if not url:
            return None
        user = item.get("user") or {}
        author = user.get("name") or user.get("username") or "Unsplash 摄影师"
        username = user.get("username") or ""
        # 按 Unsplash 条款：署名可链接到摄影师主页，图片需链接到作品页
        profile = (
            f"https://unsplash.com/@{username}{_UTM}" if username else f"https://unsplash.com{_UTM}"
        )
        photo_link = (item.get("links") or {}).get("html") or profile
        return PhotoResult(
            photo_id=item.get("id", ""),
            url=url,
            credit_text=f"Photo by {author} on Unsplash",
            credit_link=f"{photo_link}{'&' if '?' in photo_link else '?'}"
            f"utm_source=travel_guide&utm_medium=referral",
            color=item.get("color"),
        )
