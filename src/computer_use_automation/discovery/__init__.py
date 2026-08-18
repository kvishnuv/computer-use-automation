"""Typed LLM-assisted discovery interfaces and orchestration."""

from computer_use_automation.discovery.agent import DiscoveryAgent
from computer_use_automation.discovery.llm import (
    LLMClient,
    LLMConfigurationError,
    LLMResponseError,
    OpenAILLMClient,
)
from computer_use_automation.discovery.models import (
    DiscoveryAction,
    DiscoveryActionRecord,
    DiscoveryDecision,
    DiscoveryElement,
    DiscoveryEvent,
    DiscoveryEventAction,
    DiscoveryEventType,
    DiscoveryObservation,
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryState,
    DiscoveryTarget,
    DiscoveryTargetStrategy,
    LLMDecisionRequest,
    ObservationSummary,
)

__all__ = [
    "DiscoveryAction",
    "DiscoveryActionRecord",
    "DiscoveryAgent",
    "DiscoveryDecision",
    "DiscoveryElement",
    "DiscoveryEvent",
    "DiscoveryEventAction",
    "DiscoveryEventType",
    "DiscoveryObservation",
    "DiscoveryRequest",
    "DiscoveryResult",
    "DiscoveryState",
    "DiscoveryTarget",
    "DiscoveryTargetStrategy",
    "LLMClient",
    "LLMConfigurationError",
    "LLMDecisionRequest",
    "LLMResponseError",
    "ObservationSummary",
    "OpenAILLMClient",
]
