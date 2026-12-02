"""可选 LLM 客户端（OpenAI 兼容接口）。

**设计约束**
- LLM 是增强项，不是生成链路的必要依赖：未配置有效 Key 时返回 ``NullLLM``，
  整条四 Agent 链路仍可离线、可复现地跑通。
- 任何网络错误、超时、JSON 解析失败都返回 ``None``，由调用方降级到规则实现。
- 本模块不 import 业务模型，只负责「发请求 + 取 JSON」。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.core.config import settings

_PLACEHOLDER_KEY_PREFIXES = ("dev-", "test-", "your-")


def is_llm_configured() -> bool:
    key = (settings.LLM_API_KEY or "").strip()
    return bool(key) and not key.lower().startswith(_PLACEHOLDER_KEY_PREFIXES)


def extract_json(raw: str) -> dict[str, Any] | None:
    """从 LLM 返回文本里截取首个 JSON 对象（兼容 ```json 包裹与前后缀文本）。"""
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


class LLMClient:
    """LLM 抽象：``available=False`` 表示应走确定性降级路径。"""

    available: bool = False

    async def complete_json(
        self, system: str, user: str, *, temperature: float = 0.2
    ) -> dict[str, Any] | None:
        raise NotImplementedError


class NullLLM(LLMClient):
    available = False

    async def complete_json(
        self, system: str, user: str, *, temperature: float = 0.2
    ) -> dict[str, Any] | None:
        return None


class OpenAICompatibleLLM(LLMClient):
    available = True

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._api_key = api_key
        self._base_url = (base_url or settings.LLM_BASE_URL).rstrip("/")
        self._model = model or settings.LLM_MODEL
        self._timeout = timeout_seconds

    async def complete_json(
        self, system: str, user: str, *, temperature: float = 0.2
    ) -> dict[str, Any] | None:
        payload = {
            "model": self._model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=payload,
                )
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            return None
        return extract_json(content) if isinstance(content, str) else None


def build_llm() -> LLMClient:
    """按配置返回 LLM 客户端；占位 Key 或空 Key 时返回 ``NullLLM``。"""
    if not is_llm_configured():
        return NullLLM()
    return OpenAICompatibleLLM(settings.LLM_API_KEY)
