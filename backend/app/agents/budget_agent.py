"""④ 预算评审 Agent（Reflection）。

先用纯函数 ``compute_budget`` 算四项费用，再按文档 5.5 的检查清单做一致性评审。
评审输出结构化修订指令（``replace_poi`` / ``reduce_item`` / ``swap_day``），
由 PlannerAgent 执行，编排器最多迭代 2 轮；仍不达标则保留提示并继续出稿。

LLM 只用于生成一句降档建议，缺少 Key 时完全走确定性规则。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app import schemas
from app.agents.discovery_agent import CandidateSet
from app.agents.llm import LLMClient, NullLLM
from app.agents.planner_agent import Fix
from app.services.budget import compute_budget
from app.services.fixtures import haversine_m
from app.services.intent import RequirementProfile

BUDGET_TOLERANCE = Decimal("0.10")   # 超目标 10% 以上必须修订
MAX_ACTIVE_MINUTES = 12 * 60        # 每日活动时长上限
MAX_LEG_MINUTES = 45                # 同一天相邻点车程上限（normal）
MAX_LEG_DISTANCE_M = 30_000         # 超过视为跨城折返
MAX_FOOD_DISTANCE_M = 10_000        # 餐厅与上一站的合理半径
CATEGORY_TICKET = Decimal("40")     # 门票缺失时的类目基准价
MAX_FIXES_PER_ROUND = 3

_DIETARY_KEYWORDS = ("辣", "火锅", "串串", "麻婆", "水煮")

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class ReviewIssue:
    code: str
    message: str
    severity: Severity


@dataclass
class ReviewResult:
    days: list[schemas.DayPlan]
    budget: schemas.BudgetBreakdown
    issues: list[ReviewIssue]
    fixes: list[Fix]


def estimate_missing_tickets(days: list[schemas.DayPlan]) -> int:
    """门票缺失（``ticket_source="unknown"``）按类目基准价补全，返回补全条数。"""
    patched = 0
    for day in days:
        for item in day.items:
            poi = item.poi
            if item.type != "attraction" or poi is None:
                continue
            if poi.ticket_source == "unknown":
                poi.ticket_price = CATEGORY_TICKET
                poi.ticket_source = "estimated"
                item.cost = CATEGORY_TICKET
                item.note = "建议游玩；门票为类目基准价估算，以景区公示为准"
                patched += 1
    return patched


class BudgetAgent:
    def __init__(self, llm: LLMClient | None = None) -> None:
        self._llm = llm or NullLLM()

    def review(
        self,
        days: list[schemas.DayPlan],
        profile: RequirementProfile,
        candidates: CandidateSet,
    ) -> ReviewResult:
        estimated = estimate_missing_tickets(days)
        budget = compute_budget(profile.request, days)
        issues: list[ReviewIssue] = []
        fixes: list[Fix] = []

        if estimated:
            issues.append(
                ReviewIssue(
                    "TICKET_ESTIMATED",
                    f"{estimated} 个景点门票缺失，已按类目基准价 {CATEGORY_TICKET} 元估算",
                    "warning",
                )
            )

        fixes.extend(self._budget_fixes(days, profile, candidates, budget, issues))
        self._check_active_span(days, issues)
        fixes.extend(self._leg_fixes(days, candidates, issues))
        self._check_dietary(days, profile, issues)
        self._check_food_radius(days, issues)
        self._check_hotel(days, issues)

        seen: set[tuple[int, str]] = set()
        unique: list[Fix] = []
        for fix in fixes:
            key = (fix.day_index, fix.item_id)
            if key in seen:
                continue
            seen.add(key)
            unique.append(fix)

        return ReviewResult(days=days, budget=budget, issues=issues,
                            fixes=unique[:MAX_FIXES_PER_ROUND])

    async def suggestion(self, result: ReviewResult) -> str | None:
        """超预算时给一句降档建议（LLM 不可用则返回 None）。"""
        if not self._llm.available:
            return None
        errors = [issue.message for issue in result.issues if issue.severity == "error"]
        if not errors:
            return None
        data = await self._llm.complete_json(
            '你是旅行预算顾问。只输出 JSON：{"suggestion": "不超过 40 字的中文建议"}。',
            "；".join(errors),
            temperature=0.4,
        )
        text = (data or {}).get("suggestion")
        return text if isinstance(text, str) and text else None

    # ------------------------------------------------------------------ rules
    @staticmethod
    def _budget_fixes(
        days: list[schemas.DayPlan],
        profile: RequirementProfile,
        candidates: CandidateSet,
        budget: schemas.BudgetBreakdown,
        issues: list[ReviewIssue],
    ) -> list[Fix]:
        target = profile.request.total_budget
        if target is None or target <= 0:
            return []
        per_person = budget.per_person
        if per_person <= target * (Decimal("1") + BUDGET_TOLERANCE):
            return []

        over = per_person - target
        ratio = over / target
        issues.append(
            ReviewIssue(
                "BUDGET_OVER",
                f"人均 {per_person} 元，超出目标 {target} 元约 {ratio:.0%}，触发自动降档修订",
                "error",
            )
        )

        used = {
            item.poi.poi_id
            for day in days
            for item in day.items
            if item.poi is not None
        }
        unused = [poi for poi in candidates.attractions if poi.poi_id not in used]

        fixes: list[Fix] = []
        paid = sorted(
            (
                (day.day_index, item)
                for day in days
                for item in day.items
                if item.type == "attraction" and item.poi and item.poi.ticket_price > 0
            ),
            key=lambda pair: (-pair[1].poi.ticket_price, pair[1].item_id),  # type: ignore[union-attr]
        )
        for day_index, item in paid:
            if len(fixes) >= 2 or item.poi is None:
                continue
            current_price = item.poi.ticket_price
            cheaper = [
                poi
                for poi in unused
                if Decimal(str(poi.cost or 0)) < current_price
                and haversine_m(item.poi.lng, item.poi.lat, poi.lng, poi.lat) <= 20_000
            ]
            if not cheaper:
                continue
            anchor = item.poi
            cheaper.sort(
                key=lambda poi: (
                    haversine_m(anchor.lng, anchor.lat, poi.lng, poi.lat),
                    -(poi.rating or 0),
                    poi.poi_id,
                )
            )
            best = cheaper[0]
            fixes.append(Fix("replace_poi", day_index, item.item_id, poi_id=best.poi_id))
            unused.remove(best)

        if not fixes:
            for day in days:
                attractions = [item for item in day.items if item.type == "attraction"]
                if len(attractions) <= 1:
                    continue
                costliest = max(
                    attractions,
                    key=lambda item: (
                        item.poi.ticket_price if item.poi else Decimal("0"),
                        item.item_id,
                    ),
                )
                fixes.append(Fix("reduce_item", day.day_index, costliest.item_id))
                break

        if not fixes:
            issues.append(
                ReviewIssue(
                    "BUDGET_UNFIXABLE",
                    f"人均 {per_person} 元超出目标，候选集内无可替换项，建议提高预算或降低档位",
                    "warning",
                )
            )
        return fixes

    @staticmethod
    def _check_active_span(
        days: list[schemas.DayPlan], issues: list[ReviewIssue]
    ) -> None:
        for day in days:
            active = [
                item
                for item in day.items
                if item.type in ("attraction", "food") and item.start_time is not None
            ]
            if len(active) < 2:
                continue
            first = min(active, key=lambda item: item.start_time)  # type: ignore[arg-type,return-value]
            last = max(
                active,
                key=lambda item: (
                    item.start_time.hour * 60 + item.start_time.minute + item.duration_min  # type: ignore[union-attr]
                ),
            )
            start = first.start_time.hour * 60 + first.start_time.minute  # type: ignore[union-attr]
            end = last.start_time.hour * 60 + last.start_time.minute + last.duration_min  # type: ignore[union-attr]
            if end - start > MAX_ACTIVE_MINUTES:
                issues.append(
                    ReviewIssue(
                        "DAY_TOO_LONG",
                        f"第 {day.day_index + 1} 天活动时长约 {(end - start) / 60:.1f} 小时，超过 12 小时",
                        "warning",
                    )
                )

    @staticmethod
    def _leg_fixes(
        days: list[schemas.DayPlan],
        candidates: CandidateSet,
        issues: list[ReviewIssue],
    ) -> list[Fix]:
        used = {
            item.poi.poi_id
            for day in days
            for item in day.items
            if item.poi is not None
        }
        unused = [poi for poi in candidates.attractions if poi.poi_id not in used]
        fixes: list[Fix] = []
        for day in days:
            for previous, current in zip(day.items, day.items[1:], strict=False):
                leg = current.route_from_prev
                if leg is None:
                    continue
                if leg.duration_min <= MAX_LEG_MINUTES and leg.distance_m <= MAX_LEG_DISTANCE_M:
                    continue
                if current.type != "attraction" or current.poi is None or previous.poi is None:
                    continue
                anchor = previous.poi
                nearby = [
                    poi
                    for poi in unused
                    if haversine_m(anchor.lng, anchor.lat, poi.lng, poi.lat) <= 10_000
                    and Decimal(str(poi.cost or 0)) <= current.poi.ticket_price
                ]
                issues.append(
                    ReviewIssue(
                        "LONG_LEG",
                        f"第 {day.day_index + 1} 天「{previous.title} → {current.title}」"
                        f"{leg.duration_min} 分钟、{leg.distance_m / 1000:.1f}km，超过阈值",
                        "warning",
                    )
                )
                if not nearby:
                    continue
                nearby.sort(
                    key=lambda poi: (
                        haversine_m(anchor.lng, anchor.lat, poi.lng, poi.lat),
                        -(poi.rating or 0),
                        poi.poi_id,
                    )
                )
                best = nearby[0]
                fixes.append(
                    Fix("replace_poi", day.day_index, current.item_id, poi_id=best.poi_id)
                )
                unused.remove(best)
                break
        return fixes

    @staticmethod
    def _check_dietary(
        days: list[schemas.DayPlan],
        profile: RequirementProfile,
        issues: list[ReviewIssue],
    ) -> None:
        if not profile.avoid_spicy:
            return
        hits = [
            item.title
            for day in days
            for item in day.items
            if item.type == "food" and any(word in item.title for word in _DIETARY_KEYWORDS)
        ]
        if hits:
            issues.append(
                ReviewIssue(
                    "DIETARY_CONFLICT",
                    f"餐厅与「不吃辣」冲突：{'、'.join(hits)}",
                    "warning",
                )
            )

    @staticmethod
    def _check_food_radius(
        days: list[schemas.DayPlan], issues: list[ReviewIssue]
    ) -> None:
        for day in days:
            for item in day.items:
                leg = item.route_from_prev
                if item.type != "food" or leg is None:
                    continue
                if leg.mode in ("transit", "driving", "taxi") and leg.distance_m > MAX_FOOD_DISTANCE_M:
                    issues.append(
                        ReviewIssue(
                            "FOOD_FAR_AWAY",
                            f"第 {day.day_index + 1} 天「{item.title}」距上一站 "
                            f"{leg.distance_m / 1000:.1f}km，超用餐合理半径",
                            "warning",
                        )
                    )

    @staticmethod
    def _check_hotel(days: list[schemas.DayPlan], issues: list[ReviewIssue]) -> None:
        hotels = {
            item.poi.poi_id
            for day in days
            for item in day.items
            if item.type == "hotel" and item.poi is not None
        }
        if len(hotels) > 1:
            issues.append(
                ReviewIssue("HOTEL_CHANGED", "行程中途更换酒店，建议全程同一家以减少搬运", "warning")
            )
