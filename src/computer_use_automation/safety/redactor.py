"""Centralized field- and pattern-based redaction for persisted log data."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel


REDACTED = "[REDACTED]"

_DEFAULT_SAFE_FIELDS = frozenset({"member_id"})
_SENSITIVE_FIELD_FRAGMENTS = (
    "api_key",
    "authorization",
    "chain_of_thought",
    "cookie",
    "credential",
    "hidden_reasoning",
    "model_transcript",
    "password",
    "passwd",
    "private_key",
    "raw_prompt",
    "raw_response",
    "secret",
    "token",
)
_SENSITIVE_ACCOUNT_FIELDS = frozenset(
    {
        "account_number",
        "account_reference",
        "balance",
        "current_balance",
        "routing_number",
        "savings_balance",
    }
)
_TEXT_PATTERNS = (
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b[A-Z]{3}\s+-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,4})?\b"),
    re.compile(
        r"(?i)\b(?:incorrect\s+)?api[\s_-]?key\s+"
        r"(?:provided|supplied)\s*:\s*[^\s&,;]+"
    ),
    re.compile(
        r"(?i)\b(?:api[\s_-]?key|password|secret|token)\s*[=:]\s*[^\s&,;]+"
    ),
    re.compile(r"(?i)\b(?:cookie|set-cookie)\s*:\s*[^\r\n]+"),
    re.compile(r"(?<![A-Za-z0-9])/(?:Users|home)/[^/\s\"']+"),
    re.compile(r"(?i)\b[A-Z]:\\Users\\[^\\\s\"']+"),
)


class Redactor:
    """Create JSON-safe sanitized copies; never mutates caller-owned values."""

    def __init__(
        self,
        *,
        safe_fields: frozenset[str] = _DEFAULT_SAFE_FIELDS,
        sensitive_account_fields: frozenset[str] = _SENSITIVE_ACCOUNT_FIELDS,
    ) -> None:
        self._safe_fields = frozenset(_normalize_key(key) for key in safe_fields)
        self._sensitive_account_fields = frozenset(
            _normalize_key(key) for key in sensitive_account_fields
        )

    def redact(self, value: Any) -> Any:
        """Return a recursively sanitized, JSON-compatible representation."""

        if isinstance(value, BaseModel):
            return self.redact(value.model_dump(mode="json"))
        if isinstance(value, Mapping):
            return {
                str(key): self._redact_field(str(key), nested)
                for key, nested in value.items()
            }
        if isinstance(value, Sequence) and not isinstance(
            value,
            (str, bytes, bytearray),
        ):
            return [self.redact(nested) for nested in value]
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, bytes | bytearray):
            return REDACTED
        if isinstance(value, Enum):
            return self.redact(value.value)
        if isinstance(value, datetime | date):
            return value.isoformat()
        if isinstance(value, (Decimal, Path)):
            return self.redact_text(str(value))
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.redact_text(str(value))

    def redact_text(self, value: str) -> str:
        """Remove recognized sensitive substrings while retaining harmless context."""

        redacted = value
        for pattern in _TEXT_PATTERNS:
            redacted = pattern.sub(REDACTED, redacted)
        return redacted

    def _redact_field(self, key: str, value: Any) -> Any:
        normalized = _normalize_key(key)
        if normalized not in self._safe_fields and self._is_sensitive_field(normalized):
            return REDACTED
        return self.redact(value)

    def _is_sensitive_field(self, normalized: str) -> bool:
        if normalized in self._sensitive_account_fields:
            return True
        return any(fragment in normalized for fragment in _SENSITIVE_FIELD_FRAGMENTS)


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
