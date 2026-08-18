"""Evaluator-facing command line interface for the local automation demo."""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import sys
from enum import IntEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Sequence
from urllib.parse import urlsplit


DEFAULT_GOAL = (
    "Look up member {{member_id}} and return their current savings balance."
)
DEFAULT_TARGET_URL = "http://127.0.0.1:8000/"


class ExitCode(IntEnum):
    SUCCESS = 0
    BUSINESS_OUTCOME = 10
    INCOMPLETE = 20
    CONFIGURATION_ERROR = 21
    FAILURE = 22
    INTERRUPTED = 130


class CLIError(RuntimeError):
    exit_code = ExitCode.FAILURE


class CLIConfigurationError(CLIError):
    exit_code = ExitCode.CONFIGURATION_ERROR


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="computer-use-automation",
        description=(
            "Run the local synthetic computer-use discovery and deterministic "
            "replay demonstration."
        ),
        epilog=(
            "Exit codes: 0 success; 10 expected business outcome; "
            "20 discovery incomplete; 21 configuration error; "
            "22 execution failure; 130 interrupted."
        ),
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    serve_app = subcommands.add_parser(
        "serve-app",
        help="Serve the local synthetic banking application.",
        description="Serve only the local FastAPI/Jinja fake bank.",
    )
    _add_server_arguments(serve_app, default_port=8000)
    serve_app.set_defaults(handler=_serve_app)

    discover = subcommands.add_parser(
        "discover",
        help="Run genuine LLM-driven discovery and compile an artifact.",
        description=(
            "Use the configured OpenAI model to discover the local fake-bank UI, "
            "then compile and save a validated deterministic capability artifact."
        ),
    )
    discover.add_argument("--goal", default=DEFAULT_GOAL, help="Goal template.")
    discover.add_argument(
        "--target-url",
        default=DEFAULT_TARGET_URL,
        help="Approved local fake-bank URL.",
    )
    discover.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Runtime input; repeat for multiple inputs.",
    )
    discover.add_argument(
        "--artifact",
        type=Path,
        default=Path("runtime/artifacts/get_member_savings_balance.json"),
        help="Destination JSON capability artifact.",
    )
    discover.add_argument(
        "--runtime-dir",
        type=Path,
        default=Path("runtime/discovery"),
        help="Temporary structured-log and screenshot directory.",
    )
    discover.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="Optional local file containing OPENAI_API_KEY and OPENAI_MODEL.",
    )
    discover.add_argument("--max-steps", type=int, default=20)
    discover.add_argument("--timeout", type=float, default=120.0)
    _add_browser_mode_argument(discover)
    discover.set_defaults(handler=_discover)

    replay = subcommands.add_parser(
        "replay",
        help="Replay a capability deterministically with zero LLM decisions.",
        description=(
            "Load and validate an artifact, bind typed inputs, and execute only "
            "its declared deterministic steps. No LLM client is constructed."
        ),
    )
    replay.add_argument(
        "--artifact",
        type=Path,
        required=True,
        help="Validated capability JSON path.",
    )
    replay.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Runtime input; repeat for multiple inputs.",
    )
    replay.add_argument(
        "--runtime-dir",
        type=Path,
        default=Path("runtime/replay"),
        help="Temporary result, log, and screenshot directory.",
    )
    replay.add_argument(
        "--operator-state-dir",
        type=Path,
        default=Path("runtime/operator"),
        help="Local Resume/Abort bridge shared with serve-operator.",
    )
    _add_browser_mode_argument(replay)
    replay.set_defaults(handler=_replay)

    serve_operator = subcommands.add_parser(
        "serve-operator",
        help="Serve the local human-handoff operator console.",
        description=(
            "Serve the FastAPI/Jinja operator console backed by the local runtime "
            "state bridge used by replay."
        ),
    )
    _add_server_arguments(serve_operator, default_port=8001)
    serve_operator.add_argument(
        "--state-dir",
        type=Path,
        default=Path("runtime/operator"),
        help="State directory shared with replay --operator-state-dir.",
    )
    serve_operator.set_defaults(handler=_serve_operator)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except KeyboardInterrupt:
        _print_json(
            {"status": "INTERRUPTED", "error": "Command interrupted."},
            stream=sys.stderr,
        )
        return int(ExitCode.INTERRUPTED)
    except CLIError as error:
        _print_json(
            {"status": "FAILURE", "error": _safe_error(error)},
            stream=sys.stderr,
        )
        return int(error.exit_code)
    except Exception as error:
        _print_json(
            {"status": "FAILURE", "error": _safe_error(error)},
            stream=sys.stderr,
        )
        return int(ExitCode.FAILURE)


def entrypoint() -> None:
    raise SystemExit(main())


def _serve_app(args: argparse.Namespace) -> int:
    import uvicorn

    _print_json(
        {
            "status": "SERVING",
            "service": "mock-bank",
            "url": f"http://{args.host}:{args.port}/",
        }
    )
    uvicorn.run(
        "computer_use_automation.mock_bank.app:app",
        host=args.host,
        port=args.port,
        reload=False,
    )
    return int(ExitCode.SUCCESS)


def _serve_operator(args: argparse.Namespace) -> int:
    import uvicorn

    from computer_use_automation.handoff import (
        FilesystemHandoffStore,
        FilesystemOperatorBackend,
        create_operator_app,
    )

    backend = FilesystemOperatorBackend(FilesystemHandoffStore(args.state_dir))
    app = create_operator_app(backend)
    _print_json(
        {
            "status": "SERVING",
            "service": "operator-console",
            "url": f"http://{args.host}:{args.port}/operator",
            "state_dir": str(args.state_dir),
        }
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return int(ExitCode.SUCCESS)


def _discover(args: argparse.Namespace) -> int:
    return asyncio.run(_discover_async(args))


async def _discover_async(args: argparse.Namespace) -> int:
    inputs = _parse_assignments(args.input)
    if not inputs:
        raise CLIConfigurationError(
            "Discovery requires at least one --input NAME=VALUE."
        )
    _load_openai_environment(args.env_file)

    # Discovery-only imports are intentionally lazy. Replay never executes them.
    from computer_use_automation.capabilities import (
        ArtifactRecorder,
        CapabilityCompiler,
    )
    from computer_use_automation.discovery import (
        DiscoveryAgent,
        DiscoveryRequest,
        DiscoveryState,
        LLMConfigurationError,
        OpenAILLMClient,
    )
    from computer_use_automation.safety import PolicyEngine
    from computer_use_automation.surface import PlaywrightSurfaceAdapter

    request = DiscoveryRequest(
        goal_template=args.goal,
        target_url=args.target_url,
        runtime_parameters=inputs,
        max_steps=args.max_steps,
        timeout_seconds=args.timeout,
        headless=not args.headful,
    )
    surface = PlaywrightSurfaceAdapter()
    result = None
    try:
        try:
            llm_client = OpenAILLMClient.from_environment()
        except LLMConfigurationError as error:
            raise CLIConfigurationError(str(error)) from error
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=llm_client,
            policy_engine=_policy_for_target(args.target_url),
            evidence_root=args.runtime_dir,
        ).run(request)
        artifact_path: str | None = None
        capability: dict[str, str] | None = None
        if result.state is DiscoveryState.COMPLETE:
            artifact = CapabilityCompiler().compile(request, result)
            persisted = ArtifactRecorder().record(artifact, args.artifact)
            artifact_path = str(args.artifact.resolve())
            capability = {
                "id": persisted.capability.id,
                "version": persisted.capability.version,
            }

        payload = {
            "command": "discover",
            "status": result.state.value,
            "run_id": result.run_id,
            "capability": capability,
            "artifact_path": artifact_path,
            "log_path": str(
                (args.runtime_dir / result.run_id / "events.jsonl").resolve()
            ),
            "steps_completed": result.steps_completed,
            "error": result.safe_error,
        }
        _print_json(payload)
        return int(
            ExitCode.SUCCESS
            if result.state is DiscoveryState.COMPLETE
            else ExitCode.INCOMPLETE
        )
    finally:
        await surface.close()


def _replay(args: argparse.Namespace) -> int:
    return asyncio.run(_replay_async(args))


async def _replay_async(args: argparse.Namespace) -> int:
    # Do not import discovery or construct any LLM client in this command.
    from computer_use_automation.capabilities.models import CapabilityArtifact
    from computer_use_automation.handoff import (
        FilesystemHandoffStore,
        HandoffManager,
    )
    from computer_use_automation.replay import ReplayEngine, ReplayStatus
    from computer_use_automation.safety import PolicyEngine
    from computer_use_automation.surface import PlaywrightSurfaceAdapter

    if not args.artifact.is_file():
        raise CLIConfigurationError(f"Artifact not found: {args.artifact}")
    try:
        artifact = CapabilityArtifact.model_validate_json(
            args.artifact.read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise CLIConfigurationError(
            "Artifact JSON failed CapabilityArtifact validation."
        ) from error
    inputs = _typed_replay_inputs(artifact, _parse_assignments(args.input))
    surface = PlaywrightSurfaceAdapter()
    policy = _policy_for_artifact(artifact)
    manager = HandoffManager(
        surface=surface,
        policy_engine=policy,
        evidence_root=args.runtime_dir,
        control_store=FilesystemHandoffStore(args.operator_state_dir),
    )
    result = await ReplayEngine(
        surface=surface,
        policy_engine=policy,
        evidence_root=args.runtime_dir,
        headless=not args.headful,
        handoff_manager=manager,
    ).run(artifact, inputs)

    result_path = args.runtime_dir / result.run_id / "result.json"
    _atomic_json_write(result_path, result.model_dump(mode="json"))
    payload = {
        "command": "replay",
        "status": result.status.value,
        "run_id": result.run_id,
        "capability": {
            "id": result.capability_id,
            "version": result.capability_version,
        },
        "outputs": result.model_dump(mode="json")["outputs"],
        "code": result.code,
        "error_code": (
            result.error_code.value if result.error_code is not None else None
        ),
        "failed_step": result.failed_step,
        "result_path": str(result_path.resolve()),
        "log_path": str(
            (args.runtime_dir / result.run_id / "events.jsonl").resolve()
        ),
    }
    _print_json(payload)
    if result.status is ReplayStatus.SUCCESS:
        return int(ExitCode.SUCCESS)
    if result.status is ReplayStatus.BUSINESS_OUTCOME:
        return int(ExitCode.BUSINESS_OUTCOME)
    return int(ExitCode.FAILURE)


def _typed_replay_inputs(artifact: Any, raw: dict[str, str]) -> dict[str, object]:
    from computer_use_automation.capabilities.models import ParameterType

    declarations = {parameter.name: parameter for parameter in artifact.inputs}
    typed: dict[str, object] = {}
    for name, value in raw.items():
        declaration = declarations.get(name)
        if declaration is None:
            typed[name] = value
        elif declaration.type is ParameterType.INTEGER:
            try:
                typed[name] = int(value)
            except ValueError as error:
                raise CLIConfigurationError(
                    f"Input {name} must be an integer."
                ) from error
        elif declaration.type is ParameterType.BOOLEAN:
            normalized = value.casefold()
            if normalized not in {"true", "false"}:
                raise CLIConfigurationError(
                    f"Input {name} must be true or false."
                )
            typed[name] = normalized == "true"
        else:
            typed[name] = value
    return typed


def _parse_assignments(values: Sequence[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    prohibited = {
        "api_key",
        "authorization",
        "cookie",
        "credential",
        "password",
        "secret",
        "token",
    }
    for assignment in values:
        name, separator, value = assignment.partition("=")
        name = name.strip()
        if not separator or not name or not value:
            raise CLIConfigurationError(
                "Inputs must use non-empty NAME=VALUE syntax."
            )
        normalized = name.casefold().replace("-", "_")
        if any(term in normalized for term in prohibited):
            raise CLIConfigurationError(
                "Sensitive values are not accepted as CLI runtime inputs."
            )
        if name in result:
            raise CLIConfigurationError(f"Duplicate runtime input: {name}")
        result[name] = value
    return result


def _load_openai_environment(path: Path) -> None:
    if not path.is_file():
        return
    allowed = {"OPENAI_API_KEY", "OPENAI_MODEL"}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        name, separator, value = line.partition("=")
        name = name.strip()
        if separator and name in allowed:
            os.environ.setdefault(name, value.strip().strip('"').strip("'"))


def _add_server_arguments(parser: argparse.ArgumentParser, *, default_port: int) -> None:
    parser.add_argument("--host", type=_loopback_host, default="127.0.0.1")
    parser.add_argument("--port", type=_network_port, default=default_port)


def _add_browser_mode_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--headful",
        action="store_true",
        help="Show the Chromium window; required for a human handoff.",
    )


def _print_json(payload: object, *, stream: Any | None = None) -> None:
    print(
        json.dumps(payload, sort_keys=True, separators=(",", ":")),
        file=sys.stdout if stream is None else stream,
    )


def _safe_error(error: Exception) -> str:
    from computer_use_automation.safety import Redactor

    message = Redactor().redact_text(str(error)).strip() or "command failed"
    return f"{type(error).__name__}: {message}"[:1_000]


def _policy_for_target(target_url: str):
    from computer_use_automation.safety import PolicyConfig, PolicyEngine

    origin = _local_origin(target_url)
    payload = PolicyEngine.default().config.model_dump(mode="json")
    payload["allowed_origins"] = [origin]
    payload["allowed_domains"] = []
    return PolicyEngine(PolicyConfig.model_validate(payload))


def _policy_for_artifact(artifact: Any):
    from computer_use_automation.safety import PolicyConfig, PolicyEngine

    origins = [_local_origin(origin) for origin in artifact.policy.allowed_origins]
    route_patterns = {
        _route_template_pattern(route)
        for route in artifact.policy.allowed_route_templates
    }
    route_patterns.add(r"^/members/[0-9]{5}/manual-verification$")
    payload = PolicyEngine.default().config.model_dump(mode="json")
    payload["allowed_origins"] = origins
    payload["allowed_domains"] = []
    payload["allowed_route_patterns"] = sorted(route_patterns)
    return PolicyEngine(PolicyConfig.model_validate(payload))


def _route_template_pattern(route: str) -> str:
    import re

    escaped = re.escape(route)
    pattern = re.sub(r"\\\{\\\{[a-z][a-z0-9_]*\\\}\\\}", "[^/?#]+", escaped)
    return f"^{pattern}$"


def _local_origin(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname is None:
        raise CLIConfigurationError("Only local HTTP target URLs are supported.")
    try:
        _loopback_host(parsed.hostname)
    except argparse.ArgumentTypeError as error:
        raise CLIConfigurationError("Only loopback target URLs are supported.") from error
    try:
        port = parsed.port
    except ValueError as error:
        raise CLIConfigurationError("Target URL contains an invalid port.") from error
    if parsed.username or parsed.password or parsed.fragment:
        raise CLIConfigurationError(
            "Target URLs must not contain credentials or fragments."
        )
    if port not in {None, 80}:
        return f"http://{parsed.hostname}:{port}"
    return f"http://{parsed.hostname}"


def _loopback_host(value: str) -> str:
    normalized = value.casefold().strip()
    if normalized == "localhost":
        return normalized
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Host must be a loopback address.") from error
    if not address.is_loopback:
        raise argparse.ArgumentTypeError("Host must be a loopback address.")
    return normalized


def _network_port(value: str | int) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as error:
        raise argparse.ArgumentTypeError("Port must be an integer.") from error
    if not 1 <= port <= 65_535:
        raise argparse.ArgumentTypeError("Port must be between 1 and 65535.")
    return port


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


if __name__ == "__main__":
    entrypoint()
