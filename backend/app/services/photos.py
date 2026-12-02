"""行程配图服务（v2）：为景点项补 Unsplash 图片与署名。

设计要点：
- 只处理 ``attraction``，酒店/餐饮/交通不配图，避免无意义配额消耗；
- 检索词走英文（城市英文名 + 主题词），Unsplash 中文召回很差；
- 同一 query 只请求一次，返回多张图后按 POI 轮转分配，避免同一行程内重复图；
- 任何失败都只降级为「无配图」，绝不阻断行程生成。
"""

from __future__ import annotations

import asyncio
import logging

from app import schemas

logger = logging.getLogger(__name__)

# 常用目的地英文名（Unsplash 英文检索召回率显著高于中文）
_CITY_EN: dict[str, str] = {
    "北京": "Beijing", "上海": "Shanghai", "广州": "Guangzhou", "深圳": "Shenzhen",
    "成都": "Chengdu", "重庆": "Chongqing", "杭州": "Hangzhou", "西安": "Xi'an",
    "南京": "Nanjing", "苏州": "Suzhou", "武汉": "Wuhan", "长沙": "Changsha",
    "厦门": "Xiamen", "青岛": "Qingdao", "昆明": "Kunming", "丽江": "Lijiang",
    "大理": "Dali", "桂林": "Guilin", "三亚": "Sanya", "天津": "Tianjin",
    "郑州": "Zhengzhou", "济南": "Jinan", "沈阳": "Shenyang", "哈尔滨": "Harbin",
    "福州": "Fuzhou", "合肥": "Hefei", "南昌": "Nanchang", "贵阳": "Guiyang",
    "南宁": "Nanning", "兰州": "Lanzhou", "拉萨": "Lhasa", "乌鲁木齐": "Urumqi",
    "呼和浩特": "Hohhot", "银川": "Yinchuan", "西宁": "Xining", "太原": "Taiyuan",
    "石家庄": "Shijiazhuang", "长春": "Changchun", "大连": "Dalian", "珠海": "Zhuhai",
    "佛山": "Foshan", "东莞": "Dongguan", "无锡": "Wuxi", "宁波": "Ningbo",
    "温州": "Wenzhou", "常州": "Changzhou", "徐州": "Xuzhou", "洛阳": "Luoyang",
    "开封": "Kaifeng", "平遥": "Pingyao", "敦煌": "Dunhuang", "张家界": "Zhangjiajie",
    "黄山": "Huangshan", "泰山": "Mount Tai", "九寨沟": "Jiuzhaigou", "香港": "Hong Kong",
    "澳门": "Macau", "台北": "Taipei",
}

# 中文 POI 名关键词 → 英文主题词（Unsplash 英文召回率远高于中文）
_NAME_THEME: tuple[tuple[str, str], ...] = (
    ("博物馆", "museum"),
    ("美术馆", "art museum"),
    ("寺", "chinese temple"),
    ("塔", "pagoda"),
    ("宫", "palace"),
    ("古镇", "ancient town"),
    ("古城", "ancient town"),
    ("公园", "city park"),
    ("动物园", "zoo"),
    ("山", "mountain landscape"),
    ("湖", "lake"),
    ("湿地", "wetland"),
    ("街", "shopping street"),
    ("塔楼", "city skyline"),
    ("广场", "city square"),
    ("乐园", "theme park"),
    ("遗址", "historic site"),
)

_DEFAULT_THEME = "travel landmark"


class PhotoService:
    """给行程景点补图。Provider 需实现 ``search_photos(query, per_page)``。"""

    def __init__(self, provider, max_concurrency: int = 4, per_query: int = 6) -> None:
        self._provider = provider
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._per_query = per_query

    @property
    def enabled(self) -> bool:
        return bool(getattr(self._provider, "enabled", False))

    async def attach(self, itinerary: schemas.Itinerary) -> int:
        """就地填充 ``item.poi.photo_url`` / ``photo_credit``，返回填充条数。"""
        if not self.enabled:
            return 0

        city_en = _CITY_EN.get(itinerary.request.destination, itinerary.request.destination)
        groups: dict[str, list[schemas.POI]] = {}
        seen: set[str] = set()
        for day in itinerary.days:
            for item in day.items:
                poi = item.poi
                if item.type != "attraction" or poi is None:
                    continue
                if poi.poi_id in seen:
                    continue
                seen.add(poi.poi_id)
                groups.setdefault(_query_for(city_en, poi), []).append(poi)

        if not groups:
            return 0

        async def fill(query: str, pois: list[schemas.POI]) -> None:
            async with self._semaphore:
                try:
                    photos = await self._provider.search_photos(
                        query, per_page=max(self._per_query, len(pois))
                    )
                except Exception as exc:  # 配图是增强项，绝不影响主链路
                    logger.warning("配图检索异常（%s）：%s", query, exc)
                    return
            if not photos:
                return
            for index, poi in enumerate(pois):
                photo = photos[index % len(photos)]
                poi.photo_url = photo.url
                poi.photo_credit = photo.credit_text
                poi.photo_credit_link = photo.credit_link

        await asyncio.gather(*(fill(q, p) for q, p in groups.items()))
        return sum(1 for pois in groups.values() for poi in pois if poi.photo_url)


def _query_for(city_en: str, poi: schemas.POI) -> str:
    """城市英文名 + 主题词（按 POI 名关键词推断），保证英文召回。"""
    theme = _DEFAULT_THEME
    for keyword, mapped in _NAME_THEME:
        if keyword in poi.name:
            theme = mapped
            break
    return f"{city_en} {theme}".strip()
