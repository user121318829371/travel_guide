"""① 需求理解 Agent。

规则优先：用户显式输入（节奏 / 预算 / 忌口）永远覆盖 LLM 推断。
LLM 仅在「用户未填任何偏好」时补充兴趣标签，失败则保持规则结果。
"""

from __future__ import annotations

from dataclasses import replace

from app import schemas
from app.agents.llm import LLMClient, NullLLM
from app.services.intent import SUPPORTED_PREFERENCES, RequirementProfile, build_profile

_SYSTEM_PROMPT = (
    "你是旅行需求解析器。只输出 JSON："
    '{"interest_tags": ["从给定标签中选 1-3 个"]}。'
    "禁止编造标签，禁止输出解释。"
)


class IntentAgent:
    def __init__(self, llm: LLMClient | None = None) -> None:
        self._llm = llm or NullLLM()

    async def run(self, request: schemas.TravelRequest) -> RequirementProfile:
        profile = build_profile(request)
        if self._llm.available and not request.preferences:
            profile = await self._enrich_tags(profile)
        return profile

    async def _enrich_tags(self, profile: RequirementProfile) -> RequirementProfile:
        request = profile.request
        data = await self._llm.complete_json(
            _SYSTEM_PROMPT,
            f"目的地：{request.destination}；人数：{request.travelers}；"
            f"可选标签：{'、'.join(SUPPORTED_PREFERENCES)}",
            temperature=0.1,
        )
        raw_tags = (data or {}).get("interest_tags")
        if not isinstance(raw_tags, list):
            return profile
        tags = [tag for tag in raw_tags if isinstance(tag, str) and tag in SUPPORTED_PREFERENCES][:3]
        if not tags:
            return profile
        return replace(
            profile,
            preferred_tags=tuple(tags),
            notes=[*profile.notes, f"LLM 补充偏好：{'、'.join(tags)}"],
        )
