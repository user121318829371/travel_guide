"""M2 四 Agent 生成编排。

链路：需求理解（Intent）→ ReAct 检索（Discovery）→ Plan-and-Solve 编排（Planner）
→ Reflection 预算评审（Budget，最多 2 轮修订）→ 落库。

**可追溯性**：Planner 只能从 Discovery 返回的候选集选点、Reviewer 只能基于
Planner 产出的坐标与时长修订，因此任意行程项都能反查到候选 ``poi_id``，杜绝地名幻觉。

所有外部能力都通过 ``MapProvider`` 注入（ADR-004），本模块不 import 具体 Provider。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app import schemas
from app.agents.budget_agent import BudgetAgent
from app.agents.discovery_agent import DiscoveryAgent
from app.agents.intent_agent import IntentAgent
from app.agents.llm import LLMClient, NullLLM
from app.agents.planner_agent import PlannerAgent
from app.repositories.itinerary_repo import ItineraryRepository
from app.services.intent import PACE_LABEL
from app.services.photos import PhotoService
from app.tools.map_provider import MapProvider, UnsupportedDestinationError

EmitFn = Callable[[str, dict[str, Any]], Awaitable[None]]
MAX_REVIEW_ROUNDS = 2


class GenerationError(Exception):
    """可映射为 SSE ``error`` 事件与 HTTP 错误响应的业务异常。"""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class Orchestrator:
    def __init__(
        self,
        provider: MapProvider,
        repository: ItineraryRepository,
        llm: LLMClient | None = None,
        photos: PhotoService | None = None,
    ) -> None:
        client = llm or NullLLM()
        self._provider = provider
        self._repository = repository
        self._photos = photos
        self._intent = IntentAgent(client)
        self._discovery = DiscoveryAgent(provider)
        self._planner = PlannerAgent(provider, client)
        self._reviewer = BudgetAgent(client)

    async def generate(
        self,
        request: schemas.TravelRequest,
        *,
        itinerary_id: str | None = None,
        emit: EmitFn | None = None,
        device_id: str | None = None,
    ) -> schemas.Itinerary:
        itinerary_id = itinerary_id or str(uuid4())

        async def stage(step: str, progress: int, message: str) -> None:
            if emit is not None:
                await emit("stage", {"stage": step, "progress": progress, "message": message})

        # ① 需求理解
        await stage("intent", 8, "解析需求与约束")
        profile = await self._intent.run(request)

        # ② ReAct 检索候选
        await stage("discovery", 20, "ReAct 检索景点、餐饮与住宿")
        try:
            candidates = await self._discovery.run(profile)
        except UnsupportedDestinationError as exc:
            raise GenerationError("DESTINATION_UNSUPPORTED", str(exc)) from exc

        if not candidates.attractions:
            raise GenerationError(
                "NO_ATTRACTION_FOUND",
                f"「{request.destination}」暂无可排程景点，请换一个目的地重试",
                retryable=True,
            )

        # ③ Plan-and-Solve 编排
        await stage(
            "planning",
            48,
            f"Plan-and-Solve 编排逐日行程（候选景点 {len(candidates.attractions)} 个）",
        )
        days = await self._planner.run(candidates, profile)

        # ④ Reflection 预算评审 + 最多 2 轮修订
        await stage("review", 74, "预算核算与一致性评审")
        review = self._reviewer.review(days, profile, candidates)
        rounds = 0
        while review.fixes and rounds < MAX_REVIEW_ROUNDS:
            rounds += 1
            await stage(
                "review",
                74 + rounds * 4,
                f"第 {rounds} 轮自动修订：{len(review.fixes)} 条评审意见",
            )
            days = self._planner.apply_fixes(days, review.fixes, candidates, profile)
            review = self._reviewer.review(days, profile, candidates)

        degrade_reasons: list[str] = []
        planned = sum(1 for day in days for item in day.items if item.type == "attraction")
        if len(candidates.attractions) < profile.days * 3:
            degrade_reasons.append(
                f"候选景点仅 {len(candidates.attractions)} 个，低于保底 {profile.days * 3} 个"
            )
        if planned < profile.days:
            degrade_reasons.append(f"实际安排 {planned} 个景点，部分日期无景点")
        if not candidates.hotels:
            degrade_reasons.append("未找到可用住宿，未安排酒店")

        tips = list(profile.notes)
        tips.extend(candidates.notes)
        if rounds:
            tips.append(f"预算评审已执行 {rounds} 轮自动修订（上限 {MAX_REVIEW_ROUNDS} 轮）")
        for issue in review.issues[:4]:
            tips.append(f"评审提示：{issue.message}")
        suggestion = await self._reviewer.suggestion(review)
        if suggestion:
            tips.append(f"降档建议：{suggestion}")
        tips.append("行程为离线种子数据生成，景点与餐厅营业时间请出行前二次确认")
        if request.dietary:
            tips.append("如有过敏或严格忌口，建议到店前电话确认")
        tips.append("预算为静态估算，未接入实时价格（ADR-003），实际以预订页为准")

        itinerary = schemas.Itinerary(
            id=itinerary_id,
            version=1,
            provider="fixture" if type(self._provider).__name__ == "FixtureMapProvider" else "amap",
            coordinate_system=self._provider.coordinate_system,
            request=request,
            title=f"{request.destination} {profile.days} 日{PACE_LABEL[request.pace]}行程",
            days=days,
            budget=review.budget,
            tips=tips,
            degrade_reason="；".join(degrade_reasons) or None,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )

        # ⑤ 景点配图（Unsplash，增强项：失败即跳过，不影响主链路）
        if self._photos is not None and self._photos.enabled:
            await stage("photos", 88, "检索景点配图")
            try:
                await self._photos.attach(itinerary)
            except Exception as exc:  # noqa: BLE001 - 配图不允许阻断生成
                tips.append("景点配图暂不可用，不影响行程内容")

        # ⑥ 保存
        await stage("save", 94, "保存行程")
        await self._repository.save(itinerary, device_id=device_id)
        return itinerary
