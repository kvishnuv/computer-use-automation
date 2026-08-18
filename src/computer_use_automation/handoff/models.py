"""Typed contracts for same-session human control transfer."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from computer_use_automation.surface.models import (
    HumanInteractionEvent,
    SessionIdentityResult,
)


class HandoffModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ControlState(StrEnum):
    AUTOMATION_CONTROL = "AUTOMATION_CONTROL"
    PAUSED_FOR_HUMAN = "PAUSED_FOR_HUMAN"
    HUMAN_CONTROL = "HUMAN_CONTROL"
    RESUME_REQUESTED = "RESUME_REQUESTED"
    ABORTED = "ABORTED"
    COMPLETED = "COMPLETED"


class Controller(StrEnum):
    AUTOMATION = "AUTOMATION"
    HUMAN = "HUMAN"
    NONE = "NONE"


class HandoffResolution(StrEnum):
    RESUMED = "RESUMED"
    ABORTED = "ABORTED"


class ControlTransition(HandoffModel):
    timestamp: datetime
    previous_state: ControlState
    next_state: ControlState

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Control transition timestamps must include a timezone")
        return value


class InterventionRequest(HandoffModel):
    run_id: str = Field(min_length=3, max_length=100)
    goal_or_capability: str = Field(min_length=3, max_length=500)
    current_step: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=3, max_length=500)
    safe_current_state: str = Field(min_length=1, max_length=2_000)
    screenshot_path: str | None = Field(default=None, max_length=2_000)
    timestamp: datetime
    current_controller: Controller
    session: SessionIdentityResult

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Intervention timestamps must include a timezone")
        return value


class HandoffResult(HandoffModel):
    run_id: str
    resolution: HandoffResolution
    state: ControlState
    session_before: SessionIdentityResult
    session_after: SessionIdentityResult
    revalidated_state: str | None = Field(default=None, max_length=2_000)
    screenshot_path: str | None = None
    human_events: tuple[HumanInteractionEvent, ...] = ()

    @model_validator(mode="after")
    def require_session_continuity(self) -> HandoffResult:
        if self.session_before != self.session_after:
            raise ValueError("Handoff must retain the same browser, context, and page")
        if (
            self.resolution is HandoffResolution.RESUMED
            and self.state is not ControlState.AUTOMATION_CONTROL
        ):
            raise ValueError("A resumed handoff must return automation control")
        if (
            self.resolution is HandoffResolution.ABORTED
            and self.state is not ControlState.ABORTED
        ):
            raise ValueError("An aborted handoff must remain aborted")
        return self
