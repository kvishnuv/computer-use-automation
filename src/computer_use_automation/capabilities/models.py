"""Small, strict schema for deterministic reusable capability artifacts."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


SCHEMA_VERSION = "1.0"
_IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]{1,63}$"
_APPLICATION_PATTERN = r"^[a-z][a-z0-9-]{1,63}$"
_SEMVER_PATTERN = r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$"
_PLACEHOLDER_PATTERN = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
_PROHIBITED_PARAMETER_TERMS = {
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "password",
    "secret",
    "token",
}
_SECRET_VALUE_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(r"(?i)\bauthorization\s*:\s*bearer\s+\S+"),
    re.compile(r"(?i)\b(?:cookie|set-cookie)\s*:\s*\S+"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),
)
_SENSITIVE_LOCATOR_TERMS = re.compile(
    r"(?i)(?:api[_ -]?key|authorization|cookie|credential|password|secret|token)"
)


def _iter_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        strings: list[str] = []
        for key, item in value.items():
            strings.extend(_iter_strings(key))
            strings.extend(_iter_strings(item))
        return strings
    if isinstance(value, (list, tuple)):
        strings = []
        for item in value:
            strings.extend(_iter_strings(item))
        return strings
    return []


def _validate_regex(pattern: str, *, required_group: str | None = None) -> str:
    try:
        compiled = re.compile(pattern)
    except re.error as error:
        raise ValueError(f"Invalid regular expression: {error}") from error
    if required_group is not None and required_group not in compiled.groupindex:
        raise ValueError(
            f"Regular expression requires a named '{required_group}' capture group"
        )
    return pattern


def _validate_safe_url(value: str, *, origin_only: bool = False) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URLs must be absolute HTTP(S) URLs")
    if parsed.username or parsed.password:
        raise ValueError("URLs cannot contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("URLs cannot contain query parameters or fragments")
    if origin_only and parsed.path not in {"", "/"}:
        raise ValueError("Allowed origins cannot include a path")
    return value.rstrip("/") if origin_only else value


class ArtifactModel(BaseModel):
    """Strict immutable base that rejects obvious secret material."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    @model_validator(mode="after")
    def reject_secret_material(self) -> ArtifactModel:
        for value in _iter_strings(self.model_dump(mode="json")):
            if any(pattern.search(value) for pattern in _SECRET_VALUE_PATTERNS):
                raise ValueError("Capability artifacts must not contain secret material")
        return self


class ParameterType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    MONEY = "money"


class DataClassification(StrEnum):
    SYNTHETIC = "SYNTHETIC"
    NON_SENSITIVE = "NON_SENSITIVE"
    SENSITIVE_RUNTIME = "SENSITIVE_RUNTIME"


class OutputParser(StrEnum):
    STRING = "STRING"
    INTEGER = "INTEGER"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    MONEY = "MONEY"


class ActionType(StrEnum):
    NAVIGATE = "NAVIGATE"
    CLICK = "CLICK"
    FILL = "FILL"
    EXTRACT_TEXT = "EXTRACT_TEXT"
    WAIT = "WAIT"


class LocatorStrategy(StrEnum):
    ROLE_NAME = "ROLE_NAME"
    LABEL = "LABEL"
    ATTRIBUTE = "ATTRIBUTE"
    TEXT = "TEXT"
    RELATIVE = "RELATIVE"
    CSS = "CSS"


LOCATOR_PRIORITY: dict[LocatorStrategy, int] = {
    LocatorStrategy.ROLE_NAME: 1,
    LocatorStrategy.LABEL: 2,
    LocatorStrategy.ATTRIBUTE: 3,
    LocatorStrategy.TEXT: 4,
    LocatorStrategy.RELATIVE: 5,
    LocatorStrategy.CSS: 6,
}


class WaitBehavior(StrEnum):
    NONE = "NONE"
    DOM_CONTENT_LOADED = "DOM_CONTENT_LOADED"
    ACTIONABLE = "ACTIONABLE"
    VISIBLE = "VISIBLE"


class RetryCondition(StrEnum):
    LOCATOR_NOT_FOUND = "LOCATOR_NOT_FOUND"
    TIMEOUT = "TIMEOUT"
    STALE_STATE = "STALE_STATE"


class CheckpointCondition(StrEnum):
    VISIBLE = "VISIBLE"
    HIDDEN = "HIDDEN"
    TEXT_EQUALS = "TEXT_EQUALS"
    TEXT_CONTAINS = "TEXT_CONTAINS"
    URL_EQUALS = "URL_EQUALS"
    URL_CONTAINS = "URL_CONTAINS"
    OUTPUT_PRESENT = "OUTPUT_PRESENT"


class ProvenanceSource(StrEnum):
    DEVELOPMENT_FIXTURE = "DEVELOPMENT_FIXTURE"
    LLM_DISCOVERY = "LLM_DISCOVERY"


class CapabilityMetadata(ArtifactModel):
    id: str = Field(pattern=_IDENTIFIER_PATTERN)
    version: str = Field(pattern=_SEMVER_PATTERN)
    description: str = Field(min_length=10, max_length=500)
    goal_template: str = Field(min_length=10, max_length=500)


class TargetApplication(ArtifactModel):
    application: str = Field(pattern=_APPLICATION_PATTERN)
    vendor: str | None = Field(default=None, min_length=2, max_length=100)
    compatible_versions: tuple[str, ...] = Field(default=(), max_length=20)

    @field_validator("compatible_versions")
    @classmethod
    def require_unique_versions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("Compatible versions must be unique")
        return value


class InputConstraints(ArtifactModel):
    """JSON-Schema-like constraints that a later binder can apply deterministically."""

    min_length: int | None = Field(default=None, ge=0, le=10_000)
    max_length: int | None = Field(default=None, ge=1, le=10_000)
    pattern: str | None = Field(default=None, min_length=1, max_length=500)
    minimum: Decimal | None = None
    maximum: Decimal | None = None

    @field_validator("pattern")
    @classmethod
    def validate_pattern(cls, value: str | None) -> str | None:
        return _validate_regex(value) if value is not None else None

    @model_validator(mode="after")
    def validate_bounds(self) -> InputConstraints:
        if (
            self.min_length is not None
            and self.max_length is not None
            and self.min_length > self.max_length
        ):
            raise ValueError("Minimum input length cannot exceed maximum length")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("Minimum input value cannot exceed maximum value")
        return self


class InputParameter(ArtifactModel):
    name: str = Field(pattern=_IDENTIFIER_PATTERN)
    type: ParameterType
    required: bool
    description: str = Field(min_length=8, max_length=300)
    data_classification: DataClassification
    constraints: InputConstraints
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    decimal_places: int | None = Field(default=None, ge=0, le=12)
    default: str | int | bool | None = None

    @field_validator("name")
    @classmethod
    def reject_sensitive_input_names(cls, value: str) -> str:
        if any(term in value for term in _PROHIBITED_PARAMETER_TERMS):
            raise ValueError("Sensitive input declarations are not allowed")
        return value

    @model_validator(mode="after")
    def validate_type_contract(self) -> InputParameter:
        if self.required and self.default is not None:
            raise ValueError("Required inputs cannot declare a default")
        if not self.required and self.default is None:
            raise ValueError("Optional inputs require a deterministic default")
        if (
            self.data_classification is DataClassification.SENSITIVE_RUNTIME
            and self.default is not None
        ):
            raise ValueError("Sensitive runtime inputs cannot persist default values")

        string_constraints = {
            self.constraints.min_length,
            self.constraints.max_length,
            self.constraints.pattern,
        }
        numeric_constraints = {
            self.constraints.minimum,
            self.constraints.maximum,
        }
        if self.type is ParameterType.STRING:
            if any(value is not None for value in numeric_constraints):
                raise ValueError("String inputs cannot use numeric constraints")
            if self.currency is not None or self.decimal_places is not None:
                raise ValueError("String inputs cannot declare money metadata")
            if self.default is not None:
                if not isinstance(self.default, str):
                    raise ValueError("String input defaults must be strings")
                if (
                    self.constraints.min_length is not None
                    and len(self.default) < self.constraints.min_length
                ):
                    raise ValueError("String input default is shorter than min_length")
                if (
                    self.constraints.max_length is not None
                    and len(self.default) > self.constraints.max_length
                ):
                    raise ValueError("String input default is longer than max_length")
                if (
                    self.constraints.pattern is not None
                    and re.fullmatch(self.constraints.pattern, self.default) is None
                ):
                    raise ValueError("String input default does not match its pattern")
        elif self.type in {ParameterType.INTEGER, ParameterType.DECIMAL}:
            if any(value is not None for value in string_constraints):
                raise ValueError("Numeric inputs cannot use string constraints")
            if self.currency is not None:
                raise ValueError("Only money inputs may declare a currency")
            if self.type is ParameterType.INTEGER:
                if self.decimal_places is not None:
                    raise ValueError("Integer inputs cannot declare decimal places")
                for bound in (self.constraints.minimum, self.constraints.maximum):
                    if bound is not None and bound != bound.to_integral_value():
                        raise ValueError("Integer input bounds must be integral")
                if self.default is not None and (
                    not isinstance(self.default, int)
                    or isinstance(self.default, bool)
                ):
                    raise ValueError("Integer input defaults must be JSON integers")
            elif self.default is not None:
                self._validate_decimal_default(self.default)
        elif self.type is ParameterType.BOOLEAN:
            if any(
                value is not None
                for value in (*string_constraints, *numeric_constraints)
            ):
                raise ValueError("Boolean inputs cannot declare value constraints")
            if self.currency is not None or self.decimal_places is not None:
                raise ValueError("Boolean inputs cannot declare numeric metadata")
            if self.default is not None and not isinstance(self.default, bool):
                raise ValueError("Boolean input defaults must be JSON booleans")
        elif self.type is ParameterType.MONEY:
            if any(value is not None for value in string_constraints):
                raise ValueError("Money inputs cannot use string constraints")
            if self.currency is None or self.decimal_places is None:
                raise ValueError("Money inputs require currency and decimal places")
            if self.default is not None:
                self._validate_decimal_default(self.default)

        if self.default is not None and self.type is ParameterType.INTEGER:
            numeric_default = Decimal(self.default)
            self._validate_numeric_bounds(numeric_default)
        return self

    def _validate_decimal_default(self, value: str | int | bool) -> None:
        if not isinstance(value, str) or re.fullmatch(
            r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?",
            value,
        ) is None:
            raise ValueError("Decimal and money defaults must be decimal strings")
        decimal_value = Decimal(value)
        self._validate_numeric_bounds(decimal_value)
        if self.decimal_places is not None:
            actual_places = max(0, -decimal_value.as_tuple().exponent)
            if actual_places > self.decimal_places:
                raise ValueError("Input default exceeds declared decimal places")

    def _validate_numeric_bounds(self, value: Decimal) -> None:
        if self.constraints.minimum is not None and value < self.constraints.minimum:
            raise ValueError("Input default is below its minimum")
        if self.constraints.maximum is not None and value > self.constraints.maximum:
            raise ValueError("Input default is above its maximum")


class OutputNormalization(ArtifactModel):
    """Deterministic conversion from UI text to a declared output type."""

    source: Literal["TEXT_CONTENT"] = "TEXT_CONTENT"
    parser: OutputParser
    pattern: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("pattern")
    @classmethod
    def validate_pattern(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith("^") or not value.endswith("$"):
            raise ValueError("Output patterns must be anchored with ^ and $")
        return _validate_regex(value, required_group="value")


class OutputParameter(ArtifactModel):
    name: str = Field(pattern=_IDENTIFIER_PATTERN)
    type: ParameterType
    description: str = Field(min_length=8, max_length=300)
    data_classification: DataClassification
    normalization: OutputNormalization
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    decimal_places: int | None = Field(default=None, ge=0, le=12)

    @field_validator("name")
    @classmethod
    def reject_sensitive_output_names(cls, value: str) -> str:
        if any(term in value for term in _PROHIBITED_PARAMETER_TERMS):
            raise ValueError("Sensitive output declarations are not allowed")
        return value

    @model_validator(mode="after")
    def validate_currency(self) -> OutputParameter:
        expected_parser = OutputParser[self.type.name]
        if self.normalization.parser is not expected_parser:
            raise ValueError("Output parser must match the declared output type")
        if self.type is ParameterType.MONEY:
            if self.currency is None or self.decimal_places is None:
                raise ValueError(
                    "Money outputs require an ISO currency and decimal places"
                )
            if self.normalization.pattern is None:
                raise ValueError("Money outputs require an explicit extraction pattern")
        elif self.currency is not None or self.decimal_places is not None:
            raise ValueError("Only money outputs may declare money metadata")
        if (
            self.type is not ParameterType.STRING
            and self.normalization.pattern is None
        ):
            raise ValueError("Non-string outputs require an extraction pattern")
        return self


class LocatorCandidate(ArtifactModel):
    """One serializable locator with strategy-specific validation."""

    strategy: LocatorStrategy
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
    ancestor_role: str | None = Field(default=None, min_length=1, max_length=100)
    ancestor_name: str | None = Field(default=None, min_length=1, max_length=300)
    target_role: str | None = Field(default=None, min_length=1, max_length=100)
    target_name: str | None = Field(default=None, min_length=1, max_length=300)
    selector: str | None = Field(default=None, min_length=1, max_length=500)
    exact: bool | None = None
    ancestor_exact: bool | None = None
    target_exact: bool | None = None

    @model_validator(mode="after")
    def validate_strategy_fields(self) -> LocatorCandidate:
        rules: dict[LocatorStrategy, tuple[set[str], set[str]]] = {
            LocatorStrategy.ROLE_NAME: (
                {"role", "name", "exact"},
                {"role", "name", "exact"},
            ),
            LocatorStrategy.LABEL: ({"label", "exact"}, {"label", "exact"}),
            LocatorStrategy.ATTRIBUTE: (
                {"attribute", "value", "tag"},
                {"attribute", "value", "tag"},
            ),
            LocatorStrategy.TEXT: ({"text", "exact"}, {"text", "exact"}),
            LocatorStrategy.RELATIVE: (
                {
                    "ancestor_role",
                    "ancestor_name",
                    "target_role",
                    "ancestor_exact",
                    "target_exact",
                },
                {
                    "ancestor_role",
                    "ancestor_name",
                    "target_role",
                    "target_name",
                    "ancestor_exact",
                    "target_exact",
                },
            ),
            LocatorStrategy.CSS: ({"selector"}, {"selector"}),
        }
        required, allowed = rules[self.strategy]
        populated = {
            field_name
            for field_name in (
                "role",
                "name",
                "label",
                "attribute",
                "value",
                "tag",
                "text",
                "ancestor_role",
                "ancestor_name",
                "target_role",
                "target_name",
                "selector",
                "exact",
                "ancestor_exact",
                "target_exact",
            )
            if getattr(self, field_name) is not None
        }
        missing = required - populated
        unexpected = populated - allowed
        if missing:
            raise ValueError(
                f"{self.strategy} locator is missing: {', '.join(sorted(missing))}"
            )
        if unexpected:
            raise ValueError(
                f"{self.strategy} locator has invalid fields: "
                f"{', '.join(sorted(unexpected))}"
            )
        semantic_values = (
            self.name,
            self.label,
            self.value,
            self.text,
            self.ancestor_name,
            self.target_name,
            self.selector,
        )
        if any(
            "{{" in value or "}}" in value
            for value in semantic_values
            if value is not None
        ):
            raise ValueError(
                "Locator candidates must be static; parameterize step values instead"
            )
        if any(
            _SENSITIVE_LOCATOR_TERMS.search(value)
            for value in semantic_values
            if value is not None
        ):
            raise ValueError("Sensitive fields cannot be persisted as locators")
        if self.strategy is LocatorStrategy.CSS and self.selector is not None:
            lowered = self.selector.casefold()
            if ":nth-child" in lowered or ":nth-of-type" in lowered:
                raise ValueError("nth-child CSS selectors are not reusable locators")
            if lowered.startswith("xpath=") or "//" in self.selector:
                raise ValueError("XPath is not supported by this artifact schema")
        return self


class TargetLocator(ArtifactModel):
    description: str = Field(min_length=5, max_length=200)
    primary: LocatorCandidate
    fallbacks: tuple[LocatorCandidate, ...] = Field(default=(), max_length=5)

    @model_validator(mode="after")
    def validate_locator_order(self) -> TargetLocator:
        candidates = (self.primary, *self.fallbacks)
        if self.primary.strategy is LocatorStrategy.CSS:
            raise ValueError("CSS may only be used as a final fallback")
        ranks = [LOCATOR_PRIORITY[candidate.strategy] for candidate in candidates]
        if ranks != sorted(ranks):
            raise ValueError("Locator candidates must follow semantic priority order")
        if LocatorStrategy.CSS in [candidate.strategy for candidate in candidates[:-1]]:
            raise ValueError("CSS may only be the final locator candidate")
        serialized = [candidate.model_dump_json() for candidate in candidates]
        if len(serialized) != len(set(serialized)):
            raise ValueError("Duplicate locator candidates are not allowed")
        return self


class RetryPolicy(ArtifactModel):
    max_attempts: int = Field(ge=1, le=3)
    retry_on: tuple[RetryCondition, ...] = Field(default=(), max_length=3)
    backoff_ms: int = Field(default=0, ge=0, le=5_000)

    @model_validator(mode="after")
    def validate_retry_behavior(self) -> RetryPolicy:
        if len(self.retry_on) != len(set(self.retry_on)):
            raise ValueError("Retry conditions must be unique")
        if self.max_attempts == 1 and (self.retry_on or self.backoff_ms):
            raise ValueError("Single-attempt steps cannot declare retry behavior")
        if self.max_attempts > 1 and not self.retry_on:
            raise ValueError("Retried steps must declare retryable conditions")
        return self


class ExecutionPolicy(ArtifactModel):
    timeout_ms: int = Field(ge=100, le=120_000)
    wait_for: WaitBehavior
    retry: RetryPolicy


class Checkpoint(ArtifactModel):
    description: str = Field(min_length=8, max_length=300)
    condition: CheckpointCondition
    target: TargetLocator | None = None
    expected_value_template: str | None = Field(
        default=None,
        min_length=1,
        max_length=2_000,
    )
    output_name: str | None = Field(default=None, pattern=_IDENTIFIER_PATTERN)

    @model_validator(mode="after")
    def validate_condition_fields(self) -> Checkpoint:
        element_conditions = {
            CheckpointCondition.VISIBLE,
            CheckpointCondition.HIDDEN,
        }
        text_conditions = {
            CheckpointCondition.TEXT_EQUALS,
            CheckpointCondition.TEXT_CONTAINS,
        }
        url_conditions = {
            CheckpointCondition.URL_EQUALS,
            CheckpointCondition.URL_CONTAINS,
        }

        if self.condition in element_conditions:
            if (
                self.target is None
                or self.expected_value_template is not None
                or self.output_name
            ):
                raise ValueError("Visibility checkpoints require only a target")
        elif self.condition in text_conditions:
            if (
                self.target is None
                or self.expected_value_template is None
                or self.output_name
            ):
                raise ValueError("Text checkpoints require a target and expected value")
        elif self.condition in url_conditions:
            if (
                self.target is not None
                or self.expected_value_template is None
                or self.output_name
            ):
                raise ValueError("URL checkpoints require only an expected value")
            if self.condition is CheckpointCondition.URL_EQUALS:
                _validate_safe_url(self.expected_value_template)
        elif self.condition is CheckpointCondition.OUTPUT_PRESENT:
            if self.target is not None or self.expected_value_template is not None:
                raise ValueError("Output checkpoints cannot declare target or expected value")
            if self.output_name is None:
                raise ValueError("Output checkpoints require an output name")
        return self


class FinalCheckpoint(ArtifactModel):
    description: str = Field(min_length=10, max_length=300)
    all_of: tuple[Checkpoint, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def reject_duplicate_conditions(self) -> FinalCheckpoint:
        serialized = [condition.model_dump_json() for condition in self.all_of]
        if len(serialized) != len(set(serialized)):
            raise ValueError("Final checkpoint conditions must be unique")
        return self


class Step(ArtifactModel):
    id: str = Field(pattern=_IDENTIFIER_PATTERN)
    action: ActionType
    purpose: str = Field(min_length=8, max_length=300)
    target: TargetLocator | None = None
    value_template: str | None = Field(default=None, min_length=1, max_length=2_000)
    execution: ExecutionPolicy
    expected_post_state: Checkpoint | None = None
    output: str | None = Field(default=None, pattern=_IDENTIFIER_PATTERN)

    @model_validator(mode="after")
    def validate_action_shape(self) -> Step:
        if self.action is ActionType.NAVIGATE:
            if (
                self.target is not None
                or self.value_template is None
                or self.output is not None
            ):
                raise ValueError("NAVIGATE requires only a URL value")
            _validate_safe_url(self.value_template)
        elif self.action is ActionType.CLICK:
            if (
                self.target is None
                or self.value_template is not None
                or self.output is not None
            ):
                raise ValueError("CLICK requires only a target")
        elif self.action is ActionType.FILL:
            if (
                self.target is None
                or self.value_template is None
                or self.output is not None
            ):
                raise ValueError("FILL requires a target and value")
        elif self.action is ActionType.EXTRACT_TEXT:
            if (
                self.target is None
                or self.value_template is not None
                or self.output is None
            ):
                raise ValueError("EXTRACT_TEXT requires a target and output")
        elif self.action is ActionType.WAIT:
            if (
                self.target is None
                or self.value_template is not None
                or self.output is not None
            ):
                raise ValueError("WAIT requires only a target")
        return self


class BusinessOutcomeDefinition(ArtifactModel):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")
    status: Literal["BUSINESS_OUTCOME"] = "BUSINESS_OUTCOME"
    description: str = Field(min_length=10, max_length=300)
    terminal: Literal[True] = True
    detect_after_step_ids: tuple[str, ...] = Field(min_length=1, max_length=20)
    condition: Checkpoint


class Provenance(ArtifactModel):
    source: ProvenanceSource
    discovery_run_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Provenance timestamps must include a timezone")
        return value

    @model_validator(mode="after")
    def distinguish_development_provenance(self) -> Provenance:
        is_development_id = self.discovery_run_id.startswith("dev-")
        if self.source is ProvenanceSource.DEVELOPMENT_FIXTURE and not is_development_id:
            raise ValueError("Development fixture run IDs must start with 'dev-'")
        if self.source is ProvenanceSource.LLM_DISCOVERY and is_development_id:
            raise ValueError("LLM discovery provenance cannot use a development run ID")
        return self


class TenantOverrideSeam(ArtifactModel):
    description: str = Field(min_length=10, max_length=300)
    allowed_fields: tuple[Literal["steps.target"], ...] = Field(min_length=1)
    allowed_step_ids: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def require_unique_override_scope(self) -> TenantOverrideSeam:
        if len(self.allowed_fields) != len(set(self.allowed_fields)):
            raise ValueError("Tenant override fields must be unique")
        if len(self.allowed_step_ids) != len(set(self.allowed_step_ids)):
            raise ValueError("Tenant override step IDs must be unique")
        return self


class CompatibilityMetadata(ArtifactModel):
    application: str = Field(pattern=_APPLICATION_PATTERN)
    vendor: str | None = Field(default=None, min_length=2, max_length=100)
    compatible_versions: tuple[str, ...] = Field(default=(), max_length=20)
    tenant_override: TenantOverrideSeam | None = None

    @field_validator("compatible_versions")
    @classmethod
    def require_unique_versions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("Compatible versions must be unique")
        return value


class PolicyRequirements(ArtifactModel):
    """Declarative execution scope; enforcement belongs to PolicyEngine later."""

    allowed_origins: tuple[str, ...] = Field(min_length=1, max_length=10)
    allowed_route_templates: tuple[str, ...] = Field(min_length=1, max_length=50)
    allowed_actions: tuple[ActionType, ...] = Field(min_length=1, max_length=20)

    @field_validator("allowed_origins")
    @classmethod
    def validate_origins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(_validate_safe_url(origin, origin_only=True) for origin in value)
        if len(normalized) != len(set(normalized)):
            raise ValueError("Allowed origins must be unique")
        return normalized

    @field_validator("allowed_route_templates")
    @classmethod
    def validate_routes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for route in value:
            if not route.startswith("/") or route.startswith("//"):
                raise ValueError("Allowed routes must be absolute application paths")
            if "?" in route or "#" in route:
                raise ValueError("Allowed routes cannot contain query strings or fragments")
        if len(value) != len(set(value)):
            raise ValueError("Allowed route templates must be unique")
        return value

    @field_validator("allowed_actions")
    @classmethod
    def validate_actions(cls, value: tuple[ActionType, ...]) -> tuple[ActionType, ...]:
        if len(value) != len(set(value)):
            raise ValueError("Allowed actions must be unique")
        return value


class CapabilityArtifact(ArtifactModel):
    """Versioned, parameterized instructions for deterministic replay."""

    schema_version: Literal[SCHEMA_VERSION]
    capability: CapabilityMetadata
    target: TargetApplication
    inputs: tuple[InputParameter, ...] = Field(min_length=1, max_length=20)
    outputs: tuple[OutputParameter, ...] = Field(min_length=1, max_length=20)
    steps: tuple[Step, ...] = Field(min_length=1, max_length=100)
    checkpoint: FinalCheckpoint
    known_business_outcomes: tuple[BusinessOutcomeDefinition, ...] = Field(
        default=(),
        max_length=20,
    )
    provenance: Provenance
    compatibility: CompatibilityMetadata
    policy: PolicyRequirements

    @model_validator(mode="after")
    def validate_artifact_links(self) -> CapabilityArtifact:
        input_names = [parameter.name for parameter in self.inputs]
        output_names = [parameter.name for parameter in self.outputs]
        step_ids = [step.id for step in self.steps]
        outcome_codes = [outcome.code for outcome in self.known_business_outcomes]
        for label, values in (
            ("input names", input_names),
            ("output names", output_names),
            ("step IDs", step_ids),
            ("business outcome codes", outcome_codes),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"Duplicate {label} are not allowed")

        if self.target.application != self.compatibility.application:
            raise ValueError("Target and compatibility application must match")
        if self.target.vendor != self.compatibility.vendor:
            raise ValueError("Target and compatibility vendor must match")
        if self.target.compatible_versions != self.compatibility.compatible_versions:
            raise ValueError("Target and compatibility versions must match")

        all_checkpoints = (
            *self.checkpoint.all_of,
            *(outcome.condition for outcome in self.known_business_outcomes),
            *(
                step.expected_post_state
                for step in self.steps
                if step.expected_post_state is not None
            ),
        )
        declared_inputs = set(input_names)
        referenced_inputs: set[str] = set()
        step_referenced_inputs: set[str] = set()
        goal_referenced_inputs = set(
            _PLACEHOLDER_PATTERN.findall(self.capability.goal_template)
        )
        placeholder_sources = [
            ("capability goal template", self.capability.goal_template, False),
            *(
                (f"step {step.id} value template", step.value_template, True)
                for step in self.steps
                if step.value_template is not None
            ),
            *(
                (
                    f"checkpoint '{checkpoint.description}' expected value template",
                    checkpoint.expected_value_template,
                    False,
                )
                for checkpoint in all_checkpoints
                if checkpoint.expected_value_template is not None
            ),
            *(
                ("allowed route template", route, False)
                for route in self.policy.allowed_route_templates
            ),
        ]
        for source, template, is_step_value in placeholder_sources:
            placeholders = set(_PLACEHOLDER_PATTERN.findall(template))
            referenced_inputs.update(placeholders)
            if is_step_value:
                step_referenced_inputs.update(placeholders)
            remainder = _PLACEHOLDER_PATTERN.sub("", template)
            if "{{" in remainder or "}}" in remainder:
                raise ValueError(f"The {source} contains an invalid placeholder")
        unknown_inputs = referenced_inputs - declared_inputs
        if unknown_inputs:
            raise ValueError(
                f"Undeclared placeholders: {', '.join(sorted(unknown_inputs))}"
            )
        unreferenced_inputs = declared_inputs - referenced_inputs
        if unreferenced_inputs:
            raise ValueError(
                "Declared inputs must be referenced by the artifact: "
                f"{', '.join(sorted(unreferenced_inputs))}"
            )
        required_inputs = {
            parameter.name for parameter in self.inputs if parameter.required
        }
        missing_from_goal = required_inputs - goal_referenced_inputs
        if missing_from_goal:
            raise ValueError(
                "Required inputs are not parameterized in the goal template: "
                f"{', '.join(sorted(missing_from_goal))}"
            )
        missing_required = required_inputs - step_referenced_inputs
        if missing_required:
            raise ValueError(
                "Required inputs are not parameterized in an executable step: "
                f"{', '.join(sorted(missing_required))}"
            )
        produced_outputs = [step.output for step in self.steps if step.output]
        if len(produced_outputs) != len(set(produced_outputs)):
            raise ValueError("An output may be produced by only one step")
        if set(produced_outputs) != set(output_names):
            raise ValueError("Every declared output must be produced exactly once")

        checkpoint_output_names = {
            checkpoint.output_name
            for checkpoint in all_checkpoints
            if checkpoint.output_name is not None
        }
        unknown_outputs = checkpoint_output_names - set(output_names)
        if unknown_outputs:
            raise ValueError(
                f"Checkpoints reference undeclared outputs: "
                f"{', '.join(sorted(unknown_outputs))}"
            )
        final_output_names = {
            checkpoint.output_name
            for checkpoint in self.checkpoint.all_of
            if checkpoint.condition is CheckpointCondition.OUTPUT_PRESENT
            and checkpoint.output_name is not None
        }
        if final_output_names != set(output_names):
            raise ValueError("Final success must verify every declared output")
        if all(
            checkpoint.condition is CheckpointCondition.OUTPUT_PRESENT
            for checkpoint in self.checkpoint.all_of
        ):
            raise ValueError(
                "Final success requires a verifiable UI or URL condition as well as outputs"
            )

        allowed_actions = set(self.policy.allowed_actions)
        undeclared_actions = {step.action for step in self.steps} - allowed_actions
        if undeclared_actions:
            raise ValueError(
                "Steps use actions outside the declared policy scope: "
                f"{', '.join(sorted(action.value for action in undeclared_actions))}"
            )
        allowed_origins = set(self.policy.allowed_origins)
        allowed_routes = set(self.policy.allowed_route_templates)
        for step in self.steps:
            if step.action is not ActionType.NAVIGATE or step.value_template is None:
                continue
            parsed = urlsplit(step.value_template)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if origin not in allowed_origins:
                raise ValueError(
                    f"Navigation step {step.id} uses an origin outside policy scope"
                )
            if parsed.path not in allowed_routes:
                raise ValueError(
                    f"Navigation step {step.id} uses a route outside policy scope"
                )

        for outcome in self.known_business_outcomes:
            if len(outcome.detect_after_step_ids) != len(
                set(outcome.detect_after_step_ids)
            ):
                raise ValueError(
                    f"Business outcome {outcome.code} has duplicate detection steps"
                )
            unknown_detection_steps = set(outcome.detect_after_step_ids) - set(step_ids)
            if unknown_detection_steps:
                raise ValueError(
                    f"Business outcome {outcome.code} references unknown steps: "
                    f"{', '.join(sorted(unknown_detection_steps))}"
                )

        if self.compatibility.tenant_override is not None:
            unknown_steps = (
                set(self.compatibility.tenant_override.allowed_step_ids)
                - set(step_ids)
            )
            if unknown_steps:
                raise ValueError(
                    "Tenant overrides reference unknown steps: "
                    f"{', '.join(sorted(unknown_steps))}"
                )
        return self
