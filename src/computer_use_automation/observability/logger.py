"""Append-only JSONL logging with mandatory persistence-boundary redaction."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, cast

from computer_use_automation.observability.models import (
    CapabilityReference,
    EvidenceActor,
    EvidenceEvent,
    RunMode,
)
from computer_use_automation.safety import Redactor

if TYPE_CHECKING:
    from computer_use_automation.discovery.models import DiscoveryEvent
    from computer_use_automation.replay.models import ReplayResult


class EvidenceLogger:
    """Persist sanitized JSONL events and allocate run-scoped evidence paths."""

    def __init__(
        self,
        *,
        root: str | Path = "runtime",
        redactor: Redactor | None = None,
    ) -> None:
        self._root = Path(root)
        self._redactor = redactor or Redactor()
        self._lock = Lock()

    @property
    def root(self) -> Path:
        return self._root

    def log_path(self, run_id: str) -> Path:
        return self._run_directory(run_id) / "events.jsonl"

    def artifact_path(self, run_id: str, category: str, filename: str) -> Path:
        safe_category = _safe_component(category)
        safe_filename = _safe_component(filename, allow_dot=True)
        return self._run_directory(run_id) / safe_category / safe_filename

    def log(self, event: EvidenceEvent) -> Path:
        """Redact immediately before appending exactly one JSON object line."""

        payload = event.model_dump(mode="json")
        redacted = self._redactor.redact(payload)
        if not isinstance(redacted, dict):
            raise TypeError("A persisted evidence event must be a JSON object")
        line = json.dumps(redacted, sort_keys=True, separators=(",", ":")) + "\n"
        path = self.log_path(event.run_id)
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line)
        return path

    def log_discovery_event(self, event: DiscoveryEvent) -> Path:
        actor = (
            EvidenceActor.MODEL
            if event.proposed_action.value
            not in {"NAVIGATE", "OBSERVE", "SCREENSHOT", "FAILURE"}
            else EvidenceActor.AUTOMATION
        )
        target_summary = None
        if event.observation_summary is not None:
            target_summary = event.observation_summary.current_url
        checkpoint_result: str | bool | None = None
        if event.event_type.value == "TERMINAL":
            checkpoint_result = event.proposed_action.value
        error_code = None
        if event.proposed_action.value == "FAILURE":
            error_code = _mapping_string(event.action_result, "error_code")
        return self.log(
            EvidenceEvent(
                timestamp=event.timestamp,
                run_id=event.run_id,
                mode=RunMode.DISCOVERY,
                step=event.step,
                action=event.proposed_action.value,
                target_summary=target_summary,
                decision_summary=event.decision_summary,
                policy_decision=event.policy_result,
                result=event.action_result,
                checkpoint_result=checkpoint_result,
                error_code=error_code,
                actor=actor,
                evidence_paths=_mapping_paths(event.action_result),
            )
        )

    def log_replay_result(self, result: ReplayResult) -> Path:
        capability = CapabilityReference(
            id=result.capability_id,
            version=result.capability_version,
        )
        path = self.log_path(result.run_id)
        for operation in result.operations:
            is_checkpoint = operation.operation_id.startswith(
                ("postcondition:", "outcome:", "final-checkpoint:")
            )
            path = self.log(
                EvidenceEvent(
                    timestamp=operation.timestamp,
                    run_id=result.run_id,
                    mode=RunMode.REPLAY,
                    capability=capability,
                    step=operation.step_id,
                    action=operation.action,
                    target_summary=operation.safe_description,
                    policy_decision=operation.policy,
                    result={
                        "operation_id": operation.operation_id,
                        "status": operation.status.value,
                        "locator_candidate_index": (
                            operation.locator_candidate_index
                        ),
                        "used_fallback": operation.used_fallback,
                    },
                    retry_count=max(0, operation.attempt - 1),
                    checkpoint_result=(
                        operation.status.value if is_checkpoint else None
                    ),
                    actor=EvidenceActor.AUTOMATION,
                )
            )

        terminal_result: dict[str, object] = {
            "status": result.status.value,
            "code": result.code,
            "details": result.details,
            "outputs": result.outputs,
            "recoveries": result.recoveries,
            "safe_message": result.safe_message,
            "expected_state": result.expected_state,
            "observed_state": result.observed_state,
        }
        checkpoint_result = result.status.value
        path = self.log(
            EvidenceEvent(
                timestamp=result.finished_at,
                run_id=result.run_id,
                mode=RunMode.REPLAY,
                capability=capability,
                step=result.failed_step,
                action="TERMINAL",
                target_summary=result.expected_state,
                result=terminal_result,
                checkpoint_result=checkpoint_result,
                error_code=(
                    result.error_code.value if result.error_code is not None else None
                ),
                actor=EvidenceActor.SYSTEM,
                evidence_paths=result.evidence_paths,
            )
        )
        return path

    def _run_directory(self, run_id: str) -> Path:
        return self._root / _safe_component(run_id)


def _safe_component(value: str, *, allow_dot: bool = False) -> str:
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    if allow_dot:
        allowed.add(".")
    if not value or any(character not in allowed for character in value):
        raise ValueError("Evidence path components must be simple safe names")
    if value in {".", ".."}:
        raise ValueError("Evidence path components cannot traverse directories")
    return value


def _mapping_string(value: dict[str, object] | None, key: str) -> str | None:
    if value is None:
        return None
    item = value.get(key)
    return item if isinstance(item, str) else None


def _mapping_paths(value: dict[str, object] | None) -> tuple[str, ...]:
    if value is None:
        return ()
    paths = value.get("evidence_paths")
    if not isinstance(paths, list | tuple):
        return ()
    return tuple(cast(str, path) for path in paths if isinstance(path, str))
