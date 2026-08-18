import asyncio
import json
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn

from computer_use_automation import cli
from computer_use_automation.handoff import (
    ControlState,
    Controller,
    FilesystemHandoffStore,
    FilesystemOperatorBackend,
    HandoffResolution,
    InterventionRequest,
)
from computer_use_automation.surface import SessionIdentityResult


FIXTURE_PATH = (
    Path(__file__).parents[1]
    / "artifacts"
    / "development"
    / "get_member_savings_balance.json"
)


@pytest.fixture(scope="module")
def live_cli_bank_url() -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "computer_use_automation.mock_bank.app:app",
            "--app-dir",
            "src",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                output = process.communicate()[0]
                pytest.fail(f"Mock bank exited during startup:\n{output}")
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=0.25):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            pytest.fail("Timed out waiting for the CLI mock bank")
        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _artifact_for_url(tmp_path: Path, base_url: str) -> Path:
    path = tmp_path / "capability.json"
    path.write_text(
        FIXTURE_PATH.read_text(encoding="utf-8").replace(
            "http://127.0.0.1:8000",
            base_url,
        ),
        encoding="utf-8",
    )
    return path


def test_top_level_and_command_help_is_obvious(capsys) -> None:
    parser = cli.build_parser()
    help_text = parser.format_help()
    assert "serve-app" in help_text
    assert "discover" in help_text
    assert "replay" in help_text
    assert "serve-operator" in help_text
    assert "10 expected business outcome" in help_text

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["replay", "--help"])
    assert exit_info.value.code == 0
    assert "No LLM client is constructed." in " ".join(
        capsys.readouterr().out.split()
    )


def test_serve_app_dispatches_local_uvicorn(monkeypatch, capsys) -> None:
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))

    code = cli.main(["serve-app", "--port", "8123"])

    assert code == cli.ExitCode.SUCCESS
    assert calls == [
        (
            ("computer_use_automation.mock_bank.app:app",),
            {"host": "127.0.0.1", "port": 8123, "reload": False},
        )
    ]
    assert json.loads(capsys.readouterr().out)["url"] == "http://127.0.0.1:8123/"


def test_serve_operator_dispatches_console_with_shared_state(
    monkeypatch,
    tmp_path: Path,
    capsys,
) -> None:
    calls = []
    monkeypatch.setattr(
        uvicorn,
        "run",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    code = cli.main(
        [
            "serve-operator",
            "--port",
            "8124",
            "--state-dir",
            str(tmp_path),
        ]
    )

    assert code == cli.ExitCode.SUCCESS
    assert len(calls) == 1
    app = calls[0][0][0]
    assert {route.path for route in app.routes} >= {"/health", "/operator"}
    assert calls[0][1] == {"host": "127.0.0.1", "port": 8124}
    payload = json.loads(capsys.readouterr().out)
    assert payload["url"] == "http://127.0.0.1:8124/operator"
    assert payload["state_dir"] == str(tmp_path)


def test_discover_command_parses_evaluator_example_without_live_api(
    monkeypatch,
) -> None:
    captured = {}

    async def fake_discover(args):
        captured["goal"] = args.goal
        captured["inputs"] = cli._parse_assignments(args.input)
        return int(cli.ExitCode.SUCCESS)

    monkeypatch.setattr(cli, "_discover_async", fake_discover)
    code = cli.main(
        [
            "discover",
            "--goal",
            cli.DEFAULT_GOAL,
            "--input",
            "member_id=12345",
        ]
    )

    assert code == cli.ExitCode.SUCCESS
    assert captured == {
        "goal": cli.DEFAULT_GOAL,
        "inputs": {"member_id": "12345"},
    }


def test_discover_missing_model_configuration_has_configuration_exit_code(
    monkeypatch,
    tmp_path: Path,
    capsys,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)

    code = cli.main(
        [
            "discover",
            "--input",
            "member_id=12345",
            "--env-file",
            str(tmp_path / "missing.env"),
        ]
    )

    assert code == cli.ExitCode.CONFIGURATION_ERROR
    payload = json.loads(capsys.readouterr().err)
    assert payload["status"] == "FAILURE"
    assert "OPENAI_MODEL is not configured" in payload["error"]


def test_replay_cli_success_never_initializes_openai_client(
    live_cli_bank_url: str,
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    from openai import AsyncOpenAI

    def explode(*_args, **_kwargs):
        raise AssertionError("Replay initialized an OpenAI client")

    monkeypatch.setattr(AsyncOpenAI, "__init__", explode)
    artifact = _artifact_for_url(tmp_path, live_cli_bank_url)
    runtime_dir = tmp_path / "runtime"

    code = cli.main(
        [
            "replay",
            "--artifact",
            str(artifact),
            "--input",
            "member_id=12345",
            "--runtime-dir",
            str(runtime_dir),
            "--operator-state-dir",
            str(tmp_path / "operator"),
        ]
    )

    assert code == cli.ExitCode.SUCCESS
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "SUCCESS"
    assert payload["outputs"] == {
        "savings_balance": {"amount": "12750.42", "currency": "USD"}
    }
    assert Path(payload["result_path"]).is_file()
    assert Path(payload["log_path"]).is_file()


def test_replay_cli_preserves_business_outcome_exit_code(
    live_cli_bank_url: str,
    tmp_path: Path,
    capsys,
) -> None:
    artifact = _artifact_for_url(tmp_path, live_cli_bank_url)

    code = cli.main(
        [
            "replay",
            "--artifact",
            str(artifact),
            "--input",
            "member_id=99999",
            "--runtime-dir",
            str(tmp_path / "runtime-not-found"),
            "--operator-state-dir",
            str(tmp_path / "operator"),
        ]
    )

    assert code == cli.ExitCode.BUSINESS_OUTCOME
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "BUSINESS_OUTCOME"
    assert payload["code"] == "MEMBER_NOT_FOUND"


def test_missing_artifact_is_a_configuration_error(tmp_path, capsys) -> None:
    code = cli.main(
        [
            "replay",
            "--artifact",
            str(tmp_path / "missing.json"),
            "--input",
            "member_id=12345",
        ]
    )

    assert code == cli.ExitCode.CONFIGURATION_ERROR
    payload = json.loads(capsys.readouterr().err)
    assert payload["status"] == "FAILURE"
    assert "Artifact not found" in payload["error"]


def test_invalid_artifact_is_a_configuration_error(tmp_path, capsys) -> None:
    artifact = tmp_path / "invalid.json"
    artifact.write_text("{}", encoding="utf-8")

    code = cli.main(
        [
            "replay",
            "--artifact",
            str(artifact),
            "--input",
            "member_id=12345",
        ]
    )

    assert code == cli.ExitCode.CONFIGURATION_ERROR
    payload = json.loads(capsys.readouterr().err)
    assert payload["status"] == "FAILURE"
    assert "CapabilityArtifact validation" in payload["error"]


def test_filesystem_operator_bridge_sends_resume_without_sensitive_values(
    tmp_path: Path,
) -> None:
    store = FilesystemHandoffStore(tmp_path)
    run_id = "replay-0123456789abcdef0123456789abcdef"
    request = InterventionRequest(
        run_id=run_id,
        goal_or_capability="get_member_savings_balance version 0.1.0",
        current_step="submit_search",
        reason="Synthetic verification requires an operator.",
        safe_current_state="Manual Verification Required",
        timestamp=datetime.now(UTC),
        current_controller=Controller.HUMAN,
        session=SessionIdentityResult(
            session_id="session-one",
            browser_id="browser-one",
            context_id="context-one",
            page_id="page-one",
            headless=False,
        ),
    )
    store.publish(request, ControlState.HUMAN_CONTROL)
    backend = FilesystemOperatorBackend(store)

    asyncio.run(backend.resume(run_id))

    assert backend.state is ControlState.RESUME_REQUESTED
    assert store.consume_resolution(run_id) is HandoffResolution.RESUMED
    persisted = (tmp_path / run_id / "intervention.json").read_text(
        encoding="utf-8"
    )
    assert "password" not in persisted.casefold()
    assert "cookie" not in persisted.casefold()


def test_sensitive_cli_inputs_are_rejected_without_echo(capsys) -> None:
    code = cli.main(
        [
            "discover",
            "--input",
            "password=do-not-display-this-value",
        ]
    )

    assert code == cli.ExitCode.CONFIGURATION_ERROR
    stderr = capsys.readouterr().err
    assert "do-not-display-this-value" not in stderr
