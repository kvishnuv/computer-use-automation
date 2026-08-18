"""Typed, provider-neutral contracts for persisted run evidence."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from computer_use_automation.safety import PolicyDecision


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunMode(StrEnum):
    DISCOVERY = "DISCOVERY"
    REPLAY = "REPLAY"
    HANDOFF = "HANDOFF"


class EvidenceActor(StrEnum):
    SYSTEM = "SYSTEM"
    MODEL = "MODEL"
    AUTOMATION = "AUTOMATION"
    HUMAN = "HUMAN"
    OPERATOR = "OPERATOR"


class CapabilityReference(EvidenceModel):
    id: str = Field(min_length=2, max_length=100)
    version: str = Field(min_length=1, max_length=50)


class EvidenceEvent(EvidenceModel):
    """One append-only event. It intentionally has no reasoning/transcript field."""

    event_id: str = Field(
        default_factory=lambda: f"evt-{uuid4().hex}",
        pattern=r"^evt-[a-f0-9]{32}$",
    )
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    run_id: str = Field(min_length=3, max_length=100)
    mode: RunMode
    capability: CapabilityReference | None = None
    step: str | int | None = None
    action: str | None = Field(default=None, max_length=100)
    target_summary: str | None = Field(default=None, max_length=500)
    decision_summary: str | None = Field(default=None, max_length=500)
    policy_decision: PolicyDecision | None = None
    result: dict[str, object] | None = None
    retry_count: int = Field(default=0, ge=0, le=100)
    checkpoint_result: str | bool | None = Field(default=None, max_length=100)
    error_code: str | None = Field(default=None, max_length=100)
    actor: EvidenceActor
    evidence_paths: tuple[str, ...] = ()

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Evidence timestamps must include a timezone")
        return value
