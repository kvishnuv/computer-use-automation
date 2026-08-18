"""Typed deterministic replay results and diagnostic records."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from computer_use_automation.safety.policy import PolicyDecision


class ReplayModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReplayStatus(StrEnum):
    SUCCESS = "SUCCESS"
    BUSINESS_OUTCOME = "BUSINESS_OUTCOME"
    FAILURE = "FAILURE"


class ReplayErrorCode(StrEnum):
    ARTIFACT_INVALID = "ARTIFACT_INVALID"
    INPUT_VALIDATION_FAILED = "INPUT_VALIDATION_FAILED"
    POLICY_BLOCKED = "POLICY_BLOCKED"
    TARGET_NOT_FOUND = "TARGET_NOT_FOUND"
    TARGET_AMBIGUOUS = "TARGET_AMBIGUOUS"
    ACTION_FAILED = "ACTION_FAILED"
    POSTCONDITION_FAILED = "POSTCONDITION_FAILED"
    CHECKPOINT_FAILED = "CHECKPOINT_FAILED"
    OUTPUT_VALIDATION_FAILED = "OUTPUT_VALIDATION_FAILED"
    HUMAN_ABORTED = "HUMAN_ABORTED"
    UNEXPECTED_ERROR = "UNEXPECTED_ERROR"


class ReplayRecoverability(StrEnum):
    NOT_RECOVERABLE = "NOT_RECOVERABLE"
    RETRY_EXHAUSTED = "RETRY_EXHAUSTED"


class ReplayOperationStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    RECOVERABLE_RUNTIME = "RECOVERABLE_RUNTIME"
    NOT_MATCHED = "NOT_MATCHED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


class MoneyValue(ReplayModel):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    amount: Decimal

    @field_validator("amount")
    @classmethod
    def require_finite_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("Money amounts must be finite")
        return value


ReplayValue = str | int | Decimal | bool | MoneyValue


class ObservedStateSummary(ReplayModel):
    current_url: str | None = Field(default=None, max_length=2_000)
    title: str | None = Field(default=None, max_length=300)
    visible_text_excerpt: str | None = Field(default=None, max_length=1_000)
    element_count: int | None = Field(default=None, ge=0)


class RecoveryRecord(ReplayModel):
    step_id: str
    failed_attempt: int = Field(ge=1, le=3)
    condition: str
    recovered: bool


class ReplayOperationRecord(ReplayModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    operation_id: str
    step_id: str | None = None
    action: str
    attempt: int = Field(ge=1, le=3)
    policy: PolicyDecision
    status: ReplayOperationStatus
    locator_candidate_index: int | None = Field(default=None, ge=0)
    used_fallback: bool | None = None
    safe_description: str = Field(min_length=3, max_length=300)

    @field_validator("timestamp")
    @classmethod
    def require_operation_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Replay operation timestamps must include a timezone")
        return value


class ReplayResult(ReplayModel):
    status: ReplayStatus
    run_id: str = Field(pattern=r"^replay-[a-f0-9]{32}$")
    capability_id: str
    capability_version: str
    started_at: datetime
    finished_at: datetime
    outputs: dict[str, ReplayValue] = Field(default_factory=dict)
    code: str | None = None
    details: dict[str, str] = Field(default_factory=dict)
    error_code: ReplayErrorCode | None = None
    failed_step: str | None = None
    expected_state: str | None = None
    observed_state: ObservedStateSummary | None = None
    recoverability: ReplayRecoverability | None = None
    evidence_paths: tuple[str, ...] = ()
    recoveries: tuple[RecoveryRecord, ...] = ()
    operations: tuple[ReplayOperationRecord, ...] = ()
    safe_message: str | None = Field(default=None, max_length=1_000)

    @field_validator("started_at", "finished_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Replay timestamps must include a timezone")
        return value

    @model_validator(mode="after")
    def validate_status_shape(self) -> ReplayResult:
        if self.finished_at < self.started_at:
            raise ValueError("Replay cannot finish before it starts")
        failure_fields = (
            self.error_code,
            self.expected_state,
            self.recoverability,
            self.safe_message,
        )
        if self.status is ReplayStatus.SUCCESS:
            if not self.outputs or self.code is not None or any(
                value is not None for value in failure_fields
            ):
                raise ValueError("SUCCESS requires outputs and no terminal error fields")
        elif self.status is ReplayStatus.BUSINESS_OUTCOME:
            if (
                self.code is None
                or self.outputs
                or any(value is not None for value in failure_fields)
            ):
                raise ValueError(
                    "BUSINESS_OUTCOME requires a code and no outputs or error fields"
                )
        elif self.status is ReplayStatus.FAILURE:
            if (
                self.error_code is None
                or self.expected_state is None
                or self.recoverability is None
                or self.safe_message is None
                or self.outputs
                or self.code is not None
            ):
                raise ValueError("FAILURE requires complete diagnostics and no outputs")
        return self
