"""Typed, configurable policy decisions shared by discovery and replay."""

from __future__ import annotations

import re
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from typing import Literal
from urllib.parse import SplitResult, parse_qsl, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PolicyModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RiskClassification(StrEnum):
    SAFE = "SAFE"
    REQUIRES_HUMAN = "REQUIRES_HUMAN"
    BLOCKED = "BLOCKED"


class PolicyActionType(StrEnum):
    NAVIGATE = "NAVIGATE"
    OBSERVE = "OBSERVE"
    CLICK = "CLICK"
    FILL = "FILL"
    EXTRACT_TEXT = "EXTRACT_TEXT"
    WAIT = "WAIT"
    SCREENSHOT = "SCREENSHOT"
    HUMAN_INSTRUMENTATION = "HUMAN_INSTRUMENTATION"
    SIMULATED_IRREVERSIBLE = "SIMULATED_IRREVERSIBLE"
    DELETE = "DELETE"
    EXECUTE_SCRIPT = "EXECUTE_SCRIPT"


class PolicyReasonCode(StrEnum):
    SAFE_APPROVED = "SAFE_APPROVED"
    HUMAN_APPROVAL_REQUIRED = "HUMAN_APPROVAL_REQUIRED"
    ACTION_BLOCKED = "ACTION_BLOCKED"
    ACTION_NOT_CONFIGURED = "ACTION_NOT_CONFIGURED"
    TARGET_URL_REQUIRED = "TARGET_URL_REQUIRED"
    INVALID_TARGET_URL = "INVALID_TARGET_URL"
    ORIGIN_NOT_ALLOWED = "ORIGIN_NOT_ALLOWED"
    ROUTE_NOT_ALLOWED = "ROUTE_NOT_ALLOWED"
    SENSITIVE_URL_BLOCKED = "SENSITIVE_URL_BLOCKED"


class ActionRule(PolicyModel):
    classification: RiskClassification
    description: str = Field(min_length=10, max_length=300)


class PolicyConfig(PolicyModel):
    schema_version: Literal["1.0"]
    allowed_origins: tuple[str, ...] = Field(default=(), max_length=20)
    allowed_domains: tuple[str, ...] = Field(default=(), max_length=20)
    allowed_route_patterns: tuple[str, ...] = Field(min_length=1, max_length=100)
    action_rules: dict[PolicyActionType, ActionRule] = Field(min_length=1)

    @field_validator("allowed_origins")
    @classmethod
    def validate_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized: list[str] = []
        for value in values:
            parsed = urlsplit(value)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in {"", "/"}
            ):
                raise ValueError("Allowed origins must be credential-free HTTP(S) origins")
            normalized.append(_origin(parsed))
        if len(normalized) != len(set(normalized)):
            raise ValueError("Allowed origins must be unique")
        return tuple(normalized)

    @field_validator("allowed_domains")
    @classmethod
    def validate_domains(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(value.casefold().rstrip(".") for value in values)
        if any(not value or "/" in value or ":" in value for value in normalized):
            raise ValueError("Allowed domains must be hostnames without ports or paths")
        if len(normalized) != len(set(normalized)):
            raise ValueError("Allowed domains must be unique")
        return normalized

    @field_validator("allowed_route_patterns")
    @classmethod
    def validate_route_patterns(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            if not value.startswith("^") or not value.endswith("$"):
                raise ValueError("Route patterns must be anchored with ^ and $")
            try:
                re.compile(value)
            except re.error as error:
                raise ValueError(f"Invalid route pattern: {error}") from error
        if len(values) != len(set(values)):
            raise ValueError("Route patterns must be unique")
        return values

    @model_validator(mode="after")
    def require_core_rules(self) -> PolicyConfig:
        if not self.allowed_origins and not self.allowed_domains:
            raise ValueError("Policy requires at least one allowed origin or domain")
        required = {
            PolicyActionType.NAVIGATE,
            PolicyActionType.CLICK,
            PolicyActionType.FILL,
            PolicyActionType.EXTRACT_TEXT,
        }
        missing = required - set(self.action_rules)
        if missing:
            raise ValueError(
                "Policy is missing core browser actions: "
                + ", ".join(sorted(action.value for action in missing))
            )
        return self


class PolicyEvaluationRequest(PolicyModel):
    action_type: PolicyActionType
    current_url: str | None = Field(default=None, max_length=2_000)
    target_url: str | None = Field(default=None, max_length=2_000)

    @model_validator(mode="after")
    def validate_url_shape(self) -> PolicyEvaluationRequest:
        if self.action_type is PolicyActionType.NAVIGATE:
            if self.target_url is None:
                raise ValueError("Navigation policy requests require target_url")
        elif (
            self.target_url is not None
            and self.action_type is not PolicyActionType.CLICK
        ):
            raise ValueError(
                "Only navigation and destination-bearing click policy requests "
                "may declare target_url"
            )
        return self


class PolicyDecision(PolicyModel):
    allowed: bool
    classification: RiskClassification
    reason_code: PolicyReasonCode
    safe_description: str = Field(min_length=10, max_length=300)

    @model_validator(mode="after")
    def validate_allowed_semantics(self) -> PolicyDecision:
        if self.allowed is not (self.classification is RiskClassification.SAFE):
            raise ValueError("Only SAFE policy decisions may be allowed")
        return self


class PolicyEngine:
    """Evaluate typed browser actions against one immutable policy configuration."""

    def __init__(self, config: PolicyConfig) -> None:
        self.config = config
        self._route_patterns = tuple(
            re.compile(pattern) for pattern in config.allowed_route_patterns
        )

    @classmethod
    def from_json(cls, path: str | Path) -> PolicyEngine:
        config = PolicyConfig.model_validate_json(Path(path).read_text())
        return cls(config)

    @classmethod
    def default(cls) -> PolicyEngine:
        resource = files("computer_use_automation.safety").joinpath(
            "default_policy.json"
        )
        config = PolicyConfig.model_validate_json(resource.read_text())
        return cls(config)

    def evaluate(self, request: PolicyEvaluationRequest) -> PolicyDecision:
        rule = self.config.action_rules.get(request.action_type)
        if rule is None:
            return _blocked(
                PolicyReasonCode.ACTION_NOT_CONFIGURED,
                "The requested browser action is not configured and is blocked.",
            )
        if rule.classification is RiskClassification.BLOCKED:
            return _blocked(PolicyReasonCode.ACTION_BLOCKED, rule.description)

        url = request.target_url or request.current_url
        if url is None:
            return _blocked(
                PolicyReasonCode.TARGET_URL_REQUIRED,
                "Policy evaluation requires the current approved application URL.",
            )

        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            return _blocked(
                PolicyReasonCode.INVALID_TARGET_URL,
                "The browser target is not a valid credential-free HTTP(S) URL.",
            )
        if _contains_sensitive_query(parsed.query):
            return _blocked(
                PolicyReasonCode.SENSITIVE_URL_BLOCKED,
                "The browser target contains a sensitive query parameter.",
            )

        try:
            target_origin = _origin(parsed)
        except ValueError:
            return _blocked(
                PolicyReasonCode.INVALID_TARGET_URL,
                "The browser target contains an invalid network port.",
            )
        origin_allowed = target_origin in self.config.allowed_origins
        domain_allowed = parsed.hostname.casefold().rstrip(".") in {
            domain.casefold().rstrip(".") for domain in self.config.allowed_domains
        }
        if not origin_allowed and not domain_allowed:
            return _blocked(
                PolicyReasonCode.ORIGIN_NOT_ALLOWED,
                "The browser target is outside the approved application.",
            )
        if not any(pattern.fullmatch(parsed.path or "/") for pattern in self._route_patterns):
            return _blocked(
                PolicyReasonCode.ROUTE_NOT_ALLOWED,
                "The browser target route is outside the approved application scope.",
            )

        if rule.classification is RiskClassification.REQUIRES_HUMAN:
            return PolicyDecision(
                allowed=False,
                classification=RiskClassification.REQUIRES_HUMAN,
                reason_code=PolicyReasonCode.HUMAN_APPROVAL_REQUIRED,
                safe_description=rule.description,
            )
        return PolicyDecision(
            allowed=True,
            classification=RiskClassification.SAFE,
            reason_code=PolicyReasonCode.SAFE_APPROVED,
            safe_description=rule.description,
        )


def _origin(parsed: SplitResult) -> str:
    scheme = parsed.scheme.casefold()
    assert parsed.hostname is not None
    hostname = parsed.hostname.casefold().rstrip(".")
    port = parsed.port
    default_port = (scheme == "http" and port in {None, 80}) or (
        scheme == "https" and port in {None, 443}
    )
    return f"{scheme}://{hostname}" if default_port else f"{scheme}://{hostname}:{port}"


def _contains_sensitive_query(query: str) -> bool:
    sensitive_terms = {
        "api_key",
        "authorization",
        "cookie",
        "credential",
        "password",
        "secret",
        "token",
    }
    for key, _ in parse_qsl(query, keep_blank_values=True):
        normalized = key.casefold().replace("-", "_")
        if any(term in normalized for term in sensitive_terms):
            return True
    return False


def _blocked(reason_code: PolicyReasonCode, safe_description: str) -> PolicyDecision:
    return PolicyDecision(
        allowed=False,
        classification=RiskClassification.BLOCKED,
        reason_code=reason_code,
        safe_description=safe_description,
    )
