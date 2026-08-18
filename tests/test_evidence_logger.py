import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from computer_use_automation.observability import (
    EvidenceActor,
    EvidenceEvent,
    EvidenceLogger,
    RunMode,
)


RUN_ID = "replay-0123456789abcdef0123456789abcdef"


def _event(**changes: object) -> EvidenceEvent:
    values: dict[str, object] = {
        "timestamp": datetime.now(UTC),
        "run_id": RUN_ID,
        "mode": RunMode.REPLAY,
        "step": "search_member",
        "action": "FILL",
        "target_summary": "Member ID field",
        "result": {"status": "SUCCEEDED"},
        "retry_count": 0,
        "actor": EvidenceActor.AUTOMATION,
    }
    values.update(changes)
    return EvidenceEvent.model_validate(values)


def test_jsonl_is_append_only_and_contains_structured_fields(tmp_path) -> None:
    logger = EvidenceLogger(root=tmp_path)

    path = logger.log(_event())
    logger.log(_event(action="CLICK", step="submit_search"))

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first, second = (json.loads(line) for line in lines)
    assert first["run_id"] == RUN_ID
    assert first["mode"] == "REPLAY"
    assert first["action"] == "FILL"
    assert first["actor"] == "AUTOMATION"
    assert first["timestamp"]
    assert second["action"] == "CLICK"
    assert first["event_id"] != second["event_id"]


def test_every_persisted_event_is_redacted_at_the_file_boundary(tmp_path) -> None:
    logger = EvidenceLogger(root=tmp_path)
    path = logger.log(
        _event(
            result={
                "OPENAI_API_KEY": "sk-synthetic-not-a-real-key-12345",
                "Authorization": "Bearer synthetic-authorization-value",
                "password": "synthetic-password",
                "cookie": "session=synthetic-cookie",
                "access_token": "synthetic-token",
                "raw_model_transcript": "private model material",
                "hidden_reasoning": "private internal reasoning",
                "member_id": "12345",
                "message": "Synthetic SSN 123-45-6789 must not persist",
            }
        )
    )

    persisted = path.read_text(encoding="utf-8")
    payload = json.loads(persisted)
    result = payload["result"]
    assert result["member_id"] == "12345"
    assert result["OPENAI_API_KEY"] == "[REDACTED]"
    assert result["Authorization"] == "[REDACTED]"
    assert result["password"] == "[REDACTED]"
    assert result["cookie"] == "[REDACTED]"
    assert result["access_token"] == "[REDACTED]"
    assert result["raw_model_transcript"] == "[REDACTED]"
    assert result["hidden_reasoning"] == "[REDACTED]"
    for prohibited in (
        "sk-synthetic-not-a-real-key-12345",
        "synthetic-authorization-value",
        "synthetic-password",
        "synthetic-cookie",
        "synthetic-token",
        "private model material",
        "private internal reasoning",
        "123-45-6789",
    ):
        assert prohibited not in persisted


def test_safe_error_logging_and_evidence_references(tmp_path) -> None:
    logger = EvidenceLogger(root=tmp_path)
    screenshot = logger.artifact_path(
        RUN_ID,
        "screenshots",
        "search-member-failure.png",
    )
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    screenshot.write_bytes(b"synthetic screenshot")

    path = logger.log(
        _event(
            action="TERMINAL",
            error_code="TARGET_NOT_FOUND",
            checkpoint_result="FAILURE",
            evidence_paths=(str(screenshot),),
            result={
                "status": "FAILURE",
                "safe_message": (
                    "Target missing; Authorization: Bearer synthetic-secret-token"
                ),
                "observation": {
                    "current_url": "http://127.0.0.1:8000/members/search",
                    "visible_text_excerpt": "Member Search",
                },
            },
        )
    )

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["error_code"] == "TARGET_NOT_FOUND"
    assert payload["evidence_paths"] == [str(screenshot)]
    assert payload["result"]["observation"]["visible_text_excerpt"] == "Member Search"
    assert "synthetic-secret-token" not in path.read_text(encoding="utf-8")


def test_event_contract_has_no_hidden_reasoning_field() -> None:
    with pytest.raises(ValidationError):
        EvidenceEvent.model_validate(
            {
                **_event().model_dump(mode="json"),
                "hidden_reasoning": "must never be accepted",
            }
        )


def test_evidence_paths_reject_directory_traversal(tmp_path) -> None:
    logger = EvidenceLogger(root=tmp_path)

    with pytest.raises(ValueError):
        logger.artifact_path(RUN_ID, "screenshots", "../outside.png")
