import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from computer_use_automation.discovery import (
    DiscoveryAction,
    DiscoveryDecision,
    DiscoveryObservation,
    LLMConfigurationError,
    LLMDecisionRequest,
    OpenAILLMClient,
)


class FakeResponsesAPI:
    def __init__(self, decision: DiscoveryDecision) -> None:
        self.decision = decision
        self.calls: list[dict[str, Any]] = []

    async def parse(self, **kwargs: Any) -> object:
        self.calls.append(kwargs)
        return SimpleNamespace(output_parsed=self.decision)


class FakeOpenAISDK:
    def __init__(self, decision: DiscoveryDecision) -> None:
        self.responses = FakeResponsesAPI(decision)


def test_official_client_adapter_uses_typed_responses_parse_without_live_call() -> None:
    async def scenario() -> None:
        decision = DiscoveryDecision(
            action=DiscoveryAction.ESCALATE,
            decision_summary="The visible UI requests an operator.",
        )
        sdk = FakeOpenAISDK(decision)
        client = OpenAILLMClient(
            model="synthetic-model",
            api_key="synthetic-placeholder",
            client=sdk,  # type: ignore[arg-type]
        )
        request = LLMDecisionRequest(
            run_id="disc-" + "a" * 32,
            step=1,
            goal="Look up member 12345 and return their current savings balance.",
            runtime_parameters={"member_id": "12345"},
            observation=DiscoveryObservation(
                current_url="http://127.0.0.1:8000/members/12345",
                title="Manual Verification Required",
                visible_text="Manual Verification Required",
                elements=(),
                text_truncated=False,
            ),
        )

        result = await client.decide(request)

        assert result == decision
        assert len(sdk.responses.calls) == 1
        call = sdk.responses.calls[0]
        assert call["model"] == "synthetic-model"
        assert call["text_format"] is DiscoveryDecision
        assert call["store"] is False
        assert "api_key" not in call
        assert "chain-of-thought" in call["instructions"]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "environment",
    [
        {"OPENAI_MODEL": "synthetic-model"},
        {"OPENAI_API_KEY": "synthetic-placeholder"},
    ],
)
def test_openai_client_requires_environment_configuration(
    environment: dict[str, str],
) -> None:
    with pytest.raises(LLMConfigurationError):
        OpenAILLMClient.from_environment(environment)
