"""Typed contracts for bounded LLM-assisted UI discovery."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from computer_use_automation.safety import PolicyDecision


_IDENTIFIER = r"^[a-z][a-z0-9_]{1,63}$"
_PLACEHOLDER = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
_SENSITIVE_PARAMETER_TERMS = {
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "password",
    "secret",
    "token",
}


class DiscoveryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DiscoveryAction(StrEnum):
    CLICK = "CLICK"
    FILL = "FILL"
    EXTRACT = "EXTRACT"
    WAIT = "WAIT"
    COMPLETE = "COMPLETE"
    ESCALATE = "ESCALATE"


class DiscoveryTargetStrategy(StrEnum):
    ROLE_NAME = "ROLE_NAME"
    LABEL = "LABEL"
    ATTRIBUTE = "ATTRIBUTE"
    TEXT = "TEXT"


class DiscoveryTarget(DiscoveryModel):
    strategy: DiscoveryTargetStrategy
    role: str | None = Field(default=None, min_length=1, max_length=100)
    name: str | None = Field(default=None, min_length=1, max_length=300)
    label: str | None = Field(default=None, min_length=1, max_length=300)
    attribute: str | None = Field(
        default=None,
        pattern=(
            r"^(?:id|name|type|href|inputmode|autocomplete|"
            r"aria-[a-z0-9_-]+|data-[a-z0-9_-]+)$"
        ),
    )
    value: str | None = Field(default=None, min_length=1, max_length=500)
    tag: str | None = Field(
        default=None,
        pattern=r"^(?:\*|[a-zA-Z][a-zA-Z0-9-]*)$",
    )
    text: str | None = Field(default=None, min_length=1, max_length=500)
    exact: bool | None = None

    @model_validator(mode="after")
    def validate_strategy_fields(self) -> DiscoveryTarget:
        rules = {
            DiscoveryTargetStrategy.ROLE_NAME: (
                {"role", "name", "exact"},
                {"role", "name", "exact"},
            ),
            DiscoveryTargetStrategy.LABEL: (
                {"label", "exact"},
                {"label", "exact"},
            ),
            DiscoveryTargetStrategy.ATTRIBUTE: (
                {"attribute", "value", "tag"},
                {"attribute", "value", "tag"},
            ),
            DiscoveryTargetStrategy.TEXT: (
                {"text", "exact"},
                {"text", "exact"},
            ),
        }
        required, allowed = rules[self.strategy]
        field_names = {
            "role",
            "name",
            "label",
            "attribute",
            "value",
            "tag",
            "text",
            "exact",
        }
        populated = {
            field_name
            for field_name in field_names
            if getattr(self, field_name) is not None
        }
        if missing := required - populated:
            raise ValueError(
                f"{self.strategy} target is missing: {', '.join(sorted(missing))}"
            )
        if unexpected := populated - allowed:
            raise ValueError(
                f"{self.strategy} target has invalid fields: "
                f"{', '.join(sorted(unexpected))}"
            )
        return self


class DiscoveryDecision(DiscoveryModel):
    """One schema-constrained model decision; arbitrary code is impossible."""

    action: DiscoveryAction
    temporary_element_ref: str | None = Field(
        default=None,
        pattern=r"^e[1-9][0-9]*$",
    )
    semantic_target: DiscoveryTarget | None = None
    value: str | None = Field(default=None, max_length=2_000)
    output_name: str | None = Field(default=None, pattern=_IDENTIFIER)
    wait_ms: int | None = Field(default=None, ge=0, le=30_000)
    decision_summary: str = Field(min_length=3, max_length=240)

    @field_validator("decision_summary")
    @classmethod
    def normalize_summary(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Decision summary cannot be blank")
        return normalized

    @field_validator("output_name")
    @classmethod
    def reject_sensitive_output_names(cls, value: str | None) -> str | None:
        if value is not None and any(
            term in value for term in _SENSITIVE_PARAMETER_TERMS
        ):
            raise ValueError("Sensitive discovery output names are not allowed")
        return value

    @model_validator(mode="after")
    def validate_action_shape(self) -> DiscoveryDecision:
        target_count = sum(
            target is not None
            for target in (self.temporary_element_ref, self.semantic_target)
        )
        if self.action is DiscoveryAction.CLICK:
            if target_count != 1 or any(
                value is not None for value in (self.value, self.output_name, self.wait_ms)
            ):
                raise ValueError("CLICK requires exactly one target")
        elif self.action is DiscoveryAction.FILL:
            if (
                target_count != 1
                or self.value is None
                or self.output_name is not None
                or self.wait_ms is not None
            ):
                raise ValueError("FILL requires exactly one target and a value")
        elif self.action is DiscoveryAction.EXTRACT:
            if (
                target_count != 1
                or self.output_name is None
                or self.value is not None
                or self.wait_ms is not None
            ):
                raise ValueError("EXTRACT requires exactly one target and output name")
        elif self.action is DiscoveryAction.WAIT:
            if (
                target_count != 0
                or self.wait_ms is None
                or self.value is not None
                or self.output_name is not None
            ):
                raise ValueError("WAIT requires only wait_ms")
        elif self.action in {DiscoveryAction.COMPLETE, DiscoveryAction.ESCALATE}:
            if target_count != 0 or any(
                value is not None for value in (self.value, self.output_name, self.wait_ms)
            ):
                raise ValueError(f"{self.action} cannot carry action parameters")
        return self


class DiscoveryElement(DiscoveryModel):
    reference: str = Field(pattern=r"^e[1-9][0-9]*$")
    tag: str = Field(min_length=1, max_length=100)
    interactive: bool
    role: str | None = Field(default=None, max_length=100)
    accessible_name: str | None = Field(default=None, max_length=300)
    label: str | None = Field(default=None, max_length=300)
    text: str | None = Field(default=None, max_length=500)
    stable_attributes: dict[str, str] = Field(default_factory=dict, max_length=12)


class DiscoveryObservation(DiscoveryModel):
    current_url: str = Field(min_length=1, max_length=2_000)
    title: str = Field(max_length=300)
    visible_text: str = Field(max_length=8_000)
    elements: tuple[DiscoveryElement, ...] = Field(max_length=80)
    text_truncated: bool


RuntimeParameter = str | int | bool


class DiscoveryRequest(DiscoveryModel):
    goal_template: str = Field(min_length=10, max_length=1_000)
    target_url: AnyHttpUrl
    runtime_parameters: dict[str, RuntimeParameter] = Field(
        min_length=1,
        max_length=20,
    )
    max_steps: int = Field(default=20, ge=1, le=100)
    timeout_seconds: float = Field(default=120.0, gt=0, le=900)
    headless: bool = True

    @model_validator(mode="after")
    def validate_parameters(self) -> DiscoveryRequest:
        invalid_names = [
            name
            for name in self.runtime_parameters
            if re.fullmatch(_IDENTIFIER, name) is None
        ]
        if invalid_names:
            raise ValueError("Runtime parameter names must be stable identifiers")
        if any(
            term in name
            for name in self.runtime_parameters
            for term in _SENSITIVE_PARAMETER_TERMS
        ):
            raise ValueError("Sensitive runtime parameters are not allowed in discovery")
        for value in self.runtime_parameters.values():
            if isinstance(value, str) and len(value) > 2_000:
                raise ValueError("Runtime parameter values are too long")

        placeholders = set(_PLACEHOLDER.findall(self.goal_template))
        remainder = _PLACEHOLDER.sub("", self.goal_template)
        if "{{" in remainder or "}}" in remainder:
            raise ValueError("Goal template contains a malformed placeholder")
        names = set(self.runtime_parameters)
        if missing := placeholders - names:
            raise ValueError(
                "Goal template is missing runtime values for: "
                f"{', '.join(sorted(missing))}"
            )
        if unused := names - placeholders:
            raise ValueError(
                "Runtime parameters are not used by the goal template: "
                f"{', '.join(sorted(unused))}"
            )
        return self

    @property
    def resolved_goal(self) -> str:
        resolved = self.goal_template
        for name, value in self.runtime_parameters.items():
            resolved = resolved.replace(f"{{{{{name}}}}}", str(value))
        return resolved


class LLMDecisionRequest(DiscoveryModel):
    run_id: str = Field(pattern=r"^disc-[a-f0-9]{32}$")
    step: int = Field(ge=1)
    goal: str = Field(min_length=10, max_length=1_000)
    runtime_parameters: dict[str, RuntimeParameter]
    observation: DiscoveryObservation
    collected_output_names: tuple[str, ...] = ()


class DiscoveryState(StrEnum):
    COMPLETE = "COMPLETE"
    ESCALATE = "ESCALATE"
    MAX_STEPS = "MAX_STEPS"
    TIMEOUT = "TIMEOUT"
    DEAD_END = "DEAD_END"
    POLICY_BLOCKED = "POLICY_BLOCKED"
    FAILURE = "FAILURE"


class DiscoveryEventType(StrEnum):
    ACTION = "ACTION"
    OBSERVATION = "OBSERVATION"
    TERMINAL = "TERMINAL"


class DiscoveryEventAction(StrEnum):
    NAVIGATE = "NAVIGATE"
    OBSERVE = "OBSERVE"
    CLICK = "CLICK"
    FILL = "FILL"
    EXTRACT = "EXTRACT"
    WAIT = "WAIT"
    SCREENSHOT = "SCREENSHOT"
    COMPLETE = "COMPLETE"
    ESCALATE = "ESCALATE"
    FAILURE = "FAILURE"


class ObservationSummary(DiscoveryModel):
    current_url: str = Field(max_length=2_000)
    title: str = Field(max_length=300)
    visible_text_characters: int = Field(ge=0)
    element_count: int = Field(ge=0)
    interactive_element_count: int = Field(ge=0)


class DiscoveryEvent(DiscoveryModel):
    run_id: str = Field(pattern=r"^disc-[a-f0-9]{32}$")
    step: int = Field(ge=0)
    timestamp: datetime
    event_type: DiscoveryEventType
    observation_summary: ObservationSummary | None = None
    decision_summary: str = Field(min_length=3, max_length=300)
    proposed_action: DiscoveryEventAction
    policy_result: PolicyDecision | None = None
    action_result: dict[str, object] | None = None

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Discovery event timestamps must include a timezone")
        return value


class DiscoveryActionRecord(DiscoveryModel):
    """Minimal successful action data retained solely for artifact compilation."""

    step: int = Field(ge=1)
    decision: DiscoveryDecision
    source_url: str = Field(min_length=1, max_length=2_000)
    result_url: str = Field(min_length=1, max_length=2_000)
    observed_element: DiscoveryElement | None = None
    timeout_ms: int = Field(ge=100, le=120_000)

    @model_validator(mode="after")
    def require_resolved_temporary_reference(self) -> DiscoveryActionRecord:
        reference = self.decision.temporary_element_ref
        if reference is None:
            if self.observed_element is not None:
                raise ValueError(
                    "Semantic or targetless decisions cannot retain an observed element"
                )
        elif (
            self.observed_element is None
            or self.observed_element.reference != reference
        ):
            raise ValueError(
                "Temporary references require their matching observed semantic element"
            )
        if self.decision.action in {
            DiscoveryAction.COMPLETE,
            DiscoveryAction.ESCALATE,
        }:
            raise ValueError("Terminal decisions are not compilable action records")
        return self


class DiscoveryResult(DiscoveryModel):
    run_id: str = Field(pattern=r"^disc-[a-f0-9]{32}$")
    state: DiscoveryState
    steps_completed: int = Field(ge=0)
    outputs: dict[str, str]
    events: tuple[DiscoveryEvent, ...]
    action_records: tuple[DiscoveryActionRecord, ...] = ()
    session_id: str | None = None
    safe_error: str | None = Field(default=None, max_length=1_000)
    failure_observation: ObservationSummary | None = None
    evidence_paths: tuple[str, ...] = ()
