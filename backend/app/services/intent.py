"""需求理解：把 ``TravelRequest`` 归一成确定性排程参数。

M1 不调用 LLM，用显式规则把「节奏 / 偏好 / 忌口」映射为可执行参数，
保证同一请求永远产出同一份行程（可复现、可单测）。

M2 起可在此层替换为 LLM 的 ``IntentAgent``，但输出的 ``RequirementProfile``
形状保持不变，下游排程与预算不受影响。
"""

from __future__ import annotations

from dataclasses import dataclass

from app import schemas

SUPPORTED_PREFERENCES: tuple[str, ...] = (
    "自然风光",
    "人文历史",
    "美食",
    "亲子",
    "夜生活",
    "购物",
    "摄影",
    "博物馆",
    "户外运动",
)

PACE_ATTRACTIONS_PER_DAY = {"relaxed": 2, "normal": 3, "intense": 4}
PACE_VISIT_MINUTES = {"relaxed": 120, "normal": 100, "intense": 85}
PACE_LABEL = {"relaxed": "轻松", "normal": "适中", "intense": "紧凑"}

BUDGET_LABEL = {"economy": "经济", "comfort": "舒适", "luxury": "奢华"}
HOTEL_LABEL = {"hostel": "青年旅舍", "3star": "三星", "4star": "四星", "5star": "五星"}

_SPICY_NEGATIONS = ("不吃辣", "忌辣", "少辣", "微辣", "不要辣", "不辣")


@dataclass(frozen=True)
class RequirementProfile:
    """排程所需的全部确定性参数。"""

    request: schemas.TravelRequest
    days: int
    attractions_per_day: int
    visit_minutes: int
    preferred_tags: tuple[str, ...]
    avoid_spicy: bool
    notes: list[str]

    @property
    def pace_label(self) -> str:
        return PACE_LABEL[self.request.pace]


def _detect_avoid_spicy(dietary: list[str]) -> bool:
    for item in dietary:
        text = item.strip()
        if "辣" in text and any(neg in text for neg in _SPICY_NEGATIONS):
            return True
    return False


def build_profile(request: schemas.TravelRequest) -> RequirementProfile:
    """规则化解析请求。

    - 节奏 → 每日景点数 / 单景点停留时长
    - 偏好标签 → 候选排序权重（未知标签仅记录提示，不参与打分）
    - 忌口 → 餐饮筛选（M1 只实现「不吃辣」）
    """
    days = (request.end_date - request.start_date).days + 1
    unknown = [p for p in request.preferences if p not in SUPPORTED_PREFERENCES]
    valid_preferences = tuple(p for p in request.preferences if p in SUPPORTED_PREFERENCES)
    preferred_tags = valid_preferences or SUPPORTED_PREFERENCES

    avoid_spicy = _detect_avoid_spicy(request.dietary)

    notes = [
        f"按「{PACE_LABEL[request.pace]}」节奏安排，每日约 "
        f"{PACE_ATTRACTIONS_PER_DAY[request.pace]} 个景点，单景点停留约 "
        f"{PACE_VISIT_MINUTES[request.pace]} 分钟",
        f"预算档位：{BUDGET_LABEL[request.budget_level]}；住宿档位：{HOTEL_LABEL[request.hotel_level]}",
    ]
    if valid_preferences:
        notes.append(f"偏好：{'、'.join(valid_preferences)}")
    if unknown:
        notes.append(f"以下偏好暂未纳入排序：{'、'.join(unknown)}")
    if request.dietary:
        notes.append(f"饮食偏好：{'、'.join(request.dietary)}")
    if avoid_spicy:
        notes.append("已按「不吃辣」优先选择清淡餐厅")

    return RequirementProfile(
        request=request,
        days=days,
        attractions_per_day=PACE_ATTRACTIONS_PER_DAY[request.pace],
        visit_minutes=PACE_VISIT_MINUTES[request.pace],
        preferred_tags=preferred_tags,
        avoid_spicy=avoid_spicy,
        notes=notes,
    )
