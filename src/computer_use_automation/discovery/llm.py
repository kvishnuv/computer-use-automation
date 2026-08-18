"""Narrow LLM boundary with an official OpenAI Responses API implementation."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Mapping

from openai import AsyncOpenAI

from computer_use_automation.discovery.models import (
    DiscoveryDecision,
    LLMDecisionRequest,
)


_DISCOVERY_INSTRUCTIONS = """
You are selecting exactly one next UI-discovery action for a local synthetic
banking demonstration. Use the semantic observation and current goal only.

Rules:
- Return one action matching the supplied structured schema.
- Prefer a temporary element reference from the current observation. Otherwise
  use one semantic target based on role/name, label, stable attribute, or text.
- Never emit Python, JavaScript, Playwright code, CSS, XPath, or tool calls.
- Use FILL only with runtime values already supplied in the request.
- Use EXTRACT to save a requested value under a stable output_name.
- Use COMPLETE only after the required output has already been extracted.
- Use ESCALATE when the visible UI requires human intervention or no safe
  automated action should continue.
- decision_summary must be one short sentence grounded in visible UI state.
- Do not provide hidden reasoning or chain-of-thought.
""".strip()


class LLMConfigurationError(RuntimeError):
    """Raised without including credential values when configuration is absent."""


class LLMResponseError(RuntimeError):
    """Raised when the provider does not return the required typed decision."""


class LLMClient(ABC):
    """Provider-independent typed decision interface used by DiscoveryAgent."""

    @abstractmethod
    async def decide(self, request: LLMDecisionRequest) -> DiscoveryDecision:
        """Return exactly one validated discovery decision."""


class OpenAILLMClient(LLMClient):
    """Official async OpenAI SDK adapter using Responses API structured output."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        request_timeout_seconds: float = 60.0,
        client: AsyncOpenAI | None = None,
    ) -> None:
        if not model.strip():
            raise LLMConfigurationError("OPENAI_MODEL is not configured")
        if not api_key.strip():
            raise LLMConfigurationError("OPENAI_API_KEY is not configured")
        self._model = model
        self._request_timeout_seconds = request_timeout_seconds
        self._client = client or AsyncOpenAI(api_key=api_key)

    @classmethod
    def from_environment(
        cls,
        environment: Mapping[str, str] | None = None,
    ) -> OpenAILLMClient:
        values = os.environ if environment is None else environment
        api_key = values.get("OPENAI_API_KEY", "")
        model = values.get("OPENAI_MODEL", "")
        return cls(model=model, api_key=api_key)

    async def decide(self, request: LLMDecisionRequest) -> DiscoveryDecision:
        response = await self._client.responses.parse(
            model=self._model,
            instructions=_DISCOVERY_INSTRUCTIONS,
            input=request.model_dump_json(),
            text_format=DiscoveryDecision,
            max_output_tokens=800,
            store=False,
            timeout=self._request_timeout_seconds,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise LLMResponseError("The model did not return a typed discovery decision")
        return DiscoveryDecision.model_validate(parsed)
