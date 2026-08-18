"""Small local filesystem bridge between replay and the operator console."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel, ConfigDict

from computer_use_automation.handoff.models import (
    ControlState,
    HandoffResolution,
    InterventionRequest,
)
from computer_use_automation.safety import Redactor


class StoredIntervention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    intervention: InterventionRequest
    control_state: ControlState


class ResolutionSignal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    resolution: HandoffResolution


class FilesystemHandoffStore:
    """Exchange sanitized state and tiny control signals under ignored runtime/."""

    def __init__(
        self,
        root: str | Path = "runtime/operator",
        *,
        redactor: Redactor | None = None,
    ) -> None:
        self.root = Path(root)
        self._redactor = redactor or Redactor()

    def publish(
        self,
        intervention: InterventionRequest,
        control_state: ControlState,
    ) -> Path:
        stored = StoredIntervention(
            intervention=intervention,
            control_state=control_state,
        )
        payload = self._redactor.redact(stored)
        if not isinstance(payload, dict):
            raise TypeError("Stored intervention must serialize to a JSON object")
        run_path = self._run_path(intervention.run_id)
        _atomic_json_write(run_path, payload)
        _atomic_json_write(
            self.root / "active.json",
            {"run_id": intervention.run_id},
        )
        return run_path

    def read_active(self) -> StoredIntervention | None:
        active_path = self.root / "active.json"
        if not active_path.is_file():
            return None
        try:
            active = json.loads(active_path.read_text(encoding="utf-8"))
            run_id = active["run_id"]
            return self.read(run_id)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None

    def read(self, run_id: str) -> StoredIntervention | None:
        path = self._run_path(run_id)
        if not path.is_file():
            return None
        try:
            return StoredIntervention.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except ValueError:
            return None

    def request_resolution(
        self,
        run_id: str,
        resolution: HandoffResolution,
    ) -> Path:
        if self.read(run_id) is None:
            raise LookupError("Intervention not found")
        path = self._signal_path(run_id)
        _atomic_json_write(
            path,
            ResolutionSignal(
                run_id=run_id,
                resolution=resolution,
            ).model_dump(mode="json"),
        )
        return path

    def consume_resolution(self, run_id: str) -> HandoffResolution | None:
        path = self._signal_path(run_id)
        if not path.is_file():
            return None
        try:
            signal = ResolutionSignal.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except ValueError:
            return None
        if signal.run_id != run_id:
            return None
        path.unlink(missing_ok=True)
        return signal.resolution

    def _run_path(self, run_id: str) -> Path:
        return self.root / _safe_run_id(run_id) / "intervention.json"

    def _signal_path(self, run_id: str) -> Path:
        return self.root / _safe_run_id(run_id) / "control.json"


def _atomic_json_write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            json.dump(payload, temporary, sort_keys=True, separators=(",", ":"))
            temporary.write("\n")
            temporary_path = Path(temporary.name)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _safe_run_id(run_id: str) -> str:
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    if not run_id or any(character not in allowed for character in run_id):
        raise ValueError("Run IDs must be safe path components")
    return run_id
