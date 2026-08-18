import asyncio
import inspect
import json
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from computer_use_automation.capabilities.models import CapabilityArtifact
from computer_use_automation.handoff import ControlState, HandoffManager
from computer_use_automation.replay import (
    MoneyValue,
    ReplayEngine,
    ReplayErrorCode,
    ReplayOperationStatus,
    ReplayRecoverability,
    ReplayStatus,
)
from computer_use_automation.safety import PolicyConfig, PolicyEngine
from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.errors import LocatorNotFoundError
from computer_use_automation.surface.models import (
    AttributeLocator,
    ClickRequest,
    CloseResult,
    CurrentUrlResult,
    ExtractTextRequest,
    ExtractTextResult,
    FillRequest,
    HumanControlResult,
    HumanInteractionEvent,
    HumanInteractionType,
    InspectTargetRequest,
    LabelLocator,
    LocatorMatch,
    LocatorTarget,
    NavigateRequest,
    NavigationResult,
    Observation,
    ObserveRequest,
    RelativeLocator,
    RoleNameLocator,
    ScreenshotRequest,
    ScreenshotResult,
    SessionIdentityResult,
    SessionResult,
    StartSessionRequest,
    SurfaceActionResult,
    TargetInspectionResult,
    TextLocator,
    VisibleElement,
    WaitRequest,
    WaitResult,
)


FIXTURE_PATH = (
    Path(__file__).parents[1]
    / "artifacts"
    / "development"
    / "get_member_savings_balance.json"
)
LOCAL_BANK = "http://127.0.0.1:8000"


def test_replay_import_does_not_load_discovery_or_openai_sdk() -> None:
    script = """
import sys
import computer_use_automation.replay

assert 'computer_use_automation.discovery' not in sys.modules
assert 'computer_use_automation.discovery.llm' not in sys.modules
assert 'openai' not in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr


def artifact() -> CapabilityArtifact:
    return CapabilityArtifact.model_validate_json(FIXTURE_PATH.read_text())


def artifact_with_retry() -> CapabilityArtifact:
    payload = json.loads(FIXTURE_PATH.read_text())
    step = next(
        step for step in payload["steps"] if step["id"] == "open_member_search"
    )
    step["execution"]["retry"] = {
        "max_attempts": 2,
        "retry_on": ["LOCATOR_NOT_FOUND"],
        "backoff_ms": 1,
    }
    return CapabilityArtifact.model_validate_json(json.dumps(payload))


def artifact_with_ui_final_checkpoint() -> CapabilityArtifact:
    payload = json.loads(FIXTURE_PATH.read_text())
    savings_step = next(
        step for step in payload["steps"] if step["id"] == "open_savings"
    )
    output_checkpoint = next(
        checkpoint
        for checkpoint in payload["checkpoint"]["all_of"]
        if checkpoint["condition"] == "OUTPUT_PRESENT"
    )
    payload["checkpoint"]["all_of"] = [
        savings_step["expected_post_state"],
        output_checkpoint,
    ]
    return CapabilityArtifact.model_validate_json(json.dumps(payload))


class ExplodingFakeLLMClient:
    """A test canary: any accidental replay model call fails immediately."""

    def __init__(self) -> None:
        self.calls = 0

    async def decide(self, *_args, **_kwargs):
        self.calls += 1
        raise AssertionError("Replay attempted to call an LLM")


class FakeReplaySurface(SurfaceAdapter):
    def __init__(
        self,
        *,
        missing_target: str | None = None,
        missing_primary_for: str | None = None,
        transient_target: str | None = None,
        transient_failures: int = 0,
        fail_savings_heading_after: int | None = None,
        click_destination_overrides: dict[str, str] | None = None,
    ) -> None:
        self.missing_target = missing_target
        self.missing_primary_for = missing_primary_for
        self.transient_target = transient_target
        self.transient_failures = transient_failures
        self.fail_savings_heading_after = fail_savings_heading_after
        self.click_destination_overrides = click_destination_overrides or {}
        self.savings_heading_checks = 0
        self.member_id: str | None = None
        self.state = "blank"
        self.url = "about:blank"
        self.started = False
        self.closed = False
        self.operations: list[str] = []
        self.headless = True
        self.human_control_active = False
        self.identity = SessionIdentityResult(
            session_id="fake-replay-session",
            browser_id="fake-browser",
            context_id="fake-context",
            page_id="fake-page",
            headless=False,
        )

    async def start_session(self, request: StartSessionRequest) -> SessionResult:
        self.started = True
        self.headless = request.headless
        self.identity = self.identity.model_copy(update={"headless": request.headless})
        self.operations.append("start_session")
        return SessionResult(
            session_id="fake-replay-session",
            engine="chromium",
            headless=request.headless,
        )

    async def navigate(self, request: NavigateRequest) -> NavigationResult:
        self.url = str(request.url)
        self.state = "home"
        self.operations.append("navigate")
        return NavigationResult(url=self.url, title="Home", status_code=200)

    async def click(self, request: ClickRequest) -> SurfaceActionResult:
        key = self._target_key(request.target)
        self._maybe_fail(key)
        match = self._resolve(request.target)
        self.operations.append(f"click:{key}")
        if key == "Open Member Search":
            self.state = "search"
            self.url = f"{LOCAL_BANK}/members/search"
        elif key == "Search":
            assert self.member_id is not None
            self.url = f"{LOCAL_BANK}/members/{self.member_id}"
            if self.member_id == "99999":
                self.state = "not_found"
            elif self.member_id == "77777":
                self.state = "manual_verification"
            else:
                self.state = "member"
        elif key == "View Savings Account":
            assert self.member_id is not None
            self.url = f"{LOCAL_BANK}/members/{self.member_id}/accounts/savings"
            self.state = "savings"
        return SurfaceActionResult(
            operation="click",
            current_url=self.url,
            match=match,
        )

    async def inspect_target(
        self,
        request: InspectTargetRequest,
    ) -> TargetInspectionResult:
        key = self._target_key(request.target)
        match = self._resolve(request.target)
        defaults = {
            "Open Member Search": f"{LOCAL_BANK}/members/search",
            "Search": f"{LOCAL_BANK}/members/search",
            "View Savings Account": (
                f"{LOCAL_BANK}/members/{self.member_id}/accounts/savings"
                if self.member_id is not None
                else None
            ),
        }
        return TargetInspectionResult(
            current_url=self.url,
            match=match,
            navigation_url=self.click_destination_overrides.get(
                key,
                defaults.get(key),
            ),
        )

    async def fill(self, request: FillRequest) -> SurfaceActionResult:
        key = self._target_key(request.target)
        self._maybe_fail(key)
        match = self._resolve(request.target)
        self.member_id = request.value
        self.operations.append(f"fill:{key}:{request.value}")
        return SurfaceActionResult(
            operation="fill",
            current_url=self.url,
            match=match,
        )

    async def extract_text(self, request: ExtractTextRequest) -> ExtractTextResult:
        key = self._target_key(request.target)
        self._maybe_fail(key)
        match = self._resolve(request.target)
        if key != "Current balance" or self.state != "savings":
            raise LocatorNotFoundError(f"Synthetic target is unavailable: {key}")
        self.operations.append(f"extract:{key}")
        return ExtractTextResult(
            text=("USD 450.00" if self.member_id == "77777" else "USD 12750.42"),
            current_url=self.url,
            match=match,
        )

    async def wait(self, request: WaitRequest) -> WaitResult:
        if request.duration_ms is not None:
            self.operations.append(f"backoff:{request.duration_ms}")
            return WaitResult(current_url=self.url, waited_ms=request.duration_ms)
        assert request.target is not None
        key = self._target_key(request.target)
        match = self._resolve(request.target)
        if not self._checkpoint_visible(key):
            raise LocatorNotFoundError(
                f"Synthetic checkpoint is not visible: {key}"
            )
        self.operations.append(f"wait:{key}")
        return WaitResult(current_url=self.url, match=match)

    async def observe(self, request: ObserveRequest) -> Observation:
        self.operations.append("observe")
        text_by_state = {
            "home": "Member Services Home",
            "search": "Member Search",
            "member": "Member Details Test Member Checking Savings",
            "manual_verification": (
                "Manual Verification Required Automated processing cannot continue "
                "from this screen."
            ),
            "not_found": "Member Not Found",
            "savings": "Savings Account Details Current balance USD 12750.42",
        }
        visible_text = text_by_state.get(self.state, "Blank page")
        role = "dialog" if self.state == "manual_verification" else "heading"
        accessible_name = (
            "Manual Verification Required"
            if self.state == "manual_verification"
            else visible_text.split(" Current")[0]
        )
        return Observation(
            current_url=self.url,
            title=self.state.replace("_", " ").title(),
            visible_text=visible_text,
            elements=(
                VisibleElement(
                    reference="e1",
                    tag="section" if role == "dialog" else "h1",
                    interactive=False,
                    role=role,
                    accessible_name=accessible_name,
                    text=visible_text,
                ),
            ),
            captured_at=datetime.now(UTC),
        )

    async def screenshot(self, request: ScreenshotRequest) -> ScreenshotResult:
        request.path.parent.mkdir(parents=True, exist_ok=True)
        request.path.write_bytes(b"synthetic screenshot")
        self.operations.append("screenshot")
        return ScreenshotResult(
            path=str(request.path),
            bytes_written=request.path.stat().st_size,
            current_url=self.url,
        )

    async def current_url(self) -> CurrentUrlResult:
        return CurrentUrlResult(url=self.url)

    async def session_identity(self) -> SessionIdentityResult:
        return self.identity

    async def begin_human_control(self) -> HumanControlResult:
        self.human_control_active = True
        self.operations.append("begin_human_control")
        return HumanControlResult(active=True, session=self.identity)

    async def end_human_control(self) -> HumanControlResult:
        self.human_control_active = False
        self.operations.append("end_human_control")
        return HumanControlResult(
            active=False,
            session=self.identity,
            events=(
                HumanInteractionEvent(
                    timestamp=datetime.now(UTC),
                    event_type=HumanInteractionType.CLICK,
                    target_summary="button name=Complete Synthetic Verification",
                ),
            ),
        )

    async def close(self) -> CloseResult:
        self.closed = True
        self.operations.append("close")
        return CloseResult(closed=True)

    def complete_manual_verification(self) -> None:
        assert self.human_control_active
        self.state = "member"
        self.url = f"{LOCAL_BANK}/members/77777"

    def _resolve(self, target: LocatorTarget) -> LocatorMatch:
        for index, candidate in enumerate(target.candidates):
            key = self._candidate_key(candidate)
            if key == self.missing_target:
                continue
            if index == 0 and key == self.missing_primary_for:
                continue
            return LocatorMatch(
                locator=candidate,
                candidate_index=index,
                used_fallback=index > 0,
            )
        raise LocatorNotFoundError(
            f"Synthetic target is unavailable: {self._target_key(target)}"
        )

    def _maybe_fail(self, key: str) -> None:
        if key == self.missing_target:
            raise LocatorNotFoundError(f"Synthetic target is unavailable: {key}")
        if key == self.transient_target and self.transient_failures > 0:
            self.transient_failures -= 1
            raise LocatorNotFoundError(f"Synthetic delayed target: {key}")

    def _checkpoint_visible(self, key: str) -> bool:
        expected_states = {
            "Member Services Home": "home",
            "Member Search": "search",
            "Member Details": "member",
            "Member Not Found": "not_found",
            "Savings Account Details": "savings",
        }
        if key == "Savings Account Details":
            self.savings_heading_checks += 1
            if (
                self.fail_savings_heading_after is not None
                and self.savings_heading_checks > self.fail_savings_heading_after
            ):
                return False
        return expected_states.get(key) == self.state

    @staticmethod
    def _target_key(target: LocatorTarget) -> str:
        return FakeReplaySurface._candidate_key(target.primary)

    @staticmethod
    def _candidate_key(candidate) -> str:
        if isinstance(candidate, RoleNameLocator):
            return candidate.name
        if isinstance(candidate, LabelLocator):
            return candidate.label
        if isinstance(candidate, TextLocator):
            return candidate.text
        if isinstance(candidate, AttributeLocator):
            if candidate.attribute == "name" and candidate.value == "member_id":
                return "Member ID"
            return candidate.value
        if isinstance(candidate, RelativeLocator):
            return candidate.ancestor_name
        return type(candidate).__name__


def run_replay(
    surface: FakeReplaySurface,
    *,
    member_id: object = "12345",
    selected_artifact: CapabilityArtifact | None = None,
    policy: PolicyEngine | None = None,
    evidence_root: Path | str = "runtime/test-replay",
):
    return asyncio.run(
        ReplayEngine(
            surface=surface,
            policy_engine=policy or PolicyEngine.default(),
            evidence_root=evidence_root,
        ).run(
            selected_artifact or artifact(),
            {"member_id": member_id},
        )
    )


def test_successful_replay_returns_typed_balance_and_uses_no_llm(tmp_path) -> None:
    exploding_llm = ExplodingFakeLLMClient()
    surface = FakeReplaySurface()

    result = run_replay(surface, evidence_root=tmp_path)

    assert result.status is ReplayStatus.SUCCESS
    assert result.capability_id == "get_member_savings_balance"
    assert result.capability_version == "0.1.0"
    assert result.outputs == {
        "savings_balance": MoneyValue(
            currency="USD",
            amount=Decimal("12750.42"),
        )
    }
    assert exploding_llm.calls == 0
    assert "llm" not in inspect.signature(ReplayEngine).parameters
    assert surface.closed is True
    assert all(operation.policy.allowed for operation in result.operations)


def test_replay_rejects_invalid_runtime_input_before_starting_browser() -> None:
    surface = FakeReplaySurface()

    result = run_replay(surface, member_id=12345)

    assert result.status is ReplayStatus.FAILURE
    assert result.error_code is ReplayErrorCode.INPUT_VALIDATION_FAILED
    assert result.failed_step is None
    assert surface.started is False


def test_replay_revalidates_artifact_before_starting_browser() -> None:
    surface = FakeReplaySurface()
    invalid_artifact = artifact().model_copy(update={"schema_version": "999"})

    result = run_replay(surface, selected_artifact=invalid_artifact)

    assert result.status is ReplayStatus.FAILURE
    assert result.error_code is ReplayErrorCode.ARTIFACT_INVALID
    assert surface.started is False


def test_member_not_found_is_a_business_outcome_not_failure(tmp_path) -> None:
    surface = FakeReplaySurface()

    result = run_replay(surface, member_id="99999", evidence_root=tmp_path)

    assert result.status is ReplayStatus.BUSINESS_OUTCOME
    assert result.code == "MEMBER_NOT_FOUND"
    assert result.error_code is None
    assert result.outputs == {}
    assert "click:View Savings Account" not in surface.operations
    assert surface.closed is True


def test_declared_recovery_is_bounded_and_succeeds(tmp_path) -> None:
    surface = FakeReplaySurface(
        transient_target="Open Member Search",
        transient_failures=1,
    )

    result = run_replay(
        surface,
        selected_artifact=artifact_with_retry(),
        evidence_root=tmp_path,
    )

    assert result.status is ReplayStatus.SUCCESS
    assert len(result.recoveries) == 1
    assert result.recoveries[0].failed_attempt == 1
    assert result.recoveries[0].condition == "LOCATOR_NOT_FOUND"
    assert result.recoveries[0].recovered is True
    attempts = [
        operation
        for operation in result.operations
        if operation.operation_id == "step:open_member_search"
    ]
    assert [operation.attempt for operation in attempts] == [1, 2]
    assert attempts[0].status is ReplayOperationStatus.RECOVERABLE_RUNTIME
    assert surface.operations.count("backoff:1") == 1


def test_policy_block_prevents_surface_action_and_returns_failure(tmp_path) -> None:
    payload = PolicyEngine.default().config.model_dump(mode="json")
    payload["action_rules"]["CLICK"] = {
        "classification": "BLOCKED",
        "description": "Clicks are disabled by the deterministic test policy.",
    }
    policy = PolicyEngine(PolicyConfig.model_validate(payload))
    surface = FakeReplaySurface()

    result = run_replay(surface, policy=policy, evidence_root=tmp_path)

    assert result.status is ReplayStatus.FAILURE
    assert result.error_code is ReplayErrorCode.POLICY_BLOCKED
    assert result.failed_step == "open_member_search"
    assert not any(operation.startswith("click:") for operation in surface.operations)
    assert any(
        operation.status is ReplayOperationStatus.BLOCKED
        for operation in result.operations
    )


def test_resolved_external_click_destination_is_blocked_before_click(tmp_path) -> None:
    surface = FakeReplaySurface(
        click_destination_overrides={
            "Open Member Search": "https://example.test/members/search"
        }
    )

    result = run_replay(surface, evidence_root=tmp_path)

    assert result.status is ReplayStatus.FAILURE
    assert result.error_code is ReplayErrorCode.POLICY_BLOCKED
    assert result.failed_step == "open_member_search"
    assert "click:Open Member Search" not in surface.operations


def test_missing_target_returns_diagnostic_failure_and_screenshot(tmp_path) -> None:
    surface = FakeReplaySurface(missing_target="Open Member Search")

    result = run_replay(surface, evidence_root=tmp_path)

    assert result.status is ReplayStatus.FAILURE
    assert result.error_code is ReplayErrorCode.TARGET_NOT_FOUND
    assert result.failed_step == "open_member_search"
    assert result.expected_state == "Open Member Search link"
    assert result.observed_state is not None
    assert result.observed_state.current_url == f"{LOCAL_BANK}/"
    assert result.recoverability is ReplayRecoverability.NOT_RECOVERABLE
    assert len(result.evidence_paths) == 1
    assert Path(result.evidence_paths[0]).exists()
    log_path = tmp_path / result.run_id / "events.jsonl"
    persisted_events = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    terminal = persisted_events[-1]
    assert terminal["action"] == "TERMINAL"
    assert terminal["error_code"] == "TARGET_NOT_FOUND"
    assert terminal["evidence_paths"] == list(result.evidence_paths)
    assert terminal["result"]["observed_state"]["current_url"] == f"{LOCAL_BANK}/"


def test_final_checkpoint_failure_returns_structured_diagnostics(tmp_path) -> None:
    surface = FakeReplaySurface(fail_savings_heading_after=1)

    result = run_replay(
        surface,
        selected_artifact=artifact_with_ui_final_checkpoint(),
        evidence_root=tmp_path,
    )

    assert result.status is ReplayStatus.FAILURE
    assert result.error_code is ReplayErrorCode.CHECKPOINT_FAILED
    assert result.failed_step is None
    assert result.expected_state == "The Savings Account Details heading is visible."
    assert result.observed_state is not None
    assert result.evidence_paths


def test_artifact_locator_fallback_order_is_passed_to_surface(tmp_path) -> None:
    surface = FakeReplaySurface(missing_primary_for="Open Member Search")

    result = run_replay(surface, evidence_root=tmp_path)

    assert result.status is ReplayStatus.SUCCESS
    locator_operations = [
        operation
        for operation in result.operations
        if operation.locator_candidate_index is not None
    ]
    assert locator_operations
    open_search = next(
        operation
        for operation in locator_operations
        if operation.operation_id == "step:open_member_search"
    )
    assert open_search.locator_candidate_index == 1
    assert open_search.used_fallback is True


def test_member_77777_resumes_same_session_and_completes_replay(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeReplaySurface()
        manager = HandoffManager(
            surface=surface,
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        )
        task = asyncio.create_task(
            ReplayEngine(
                surface=surface,
                policy_engine=PolicyEngine.default(),
                evidence_root=tmp_path,
                headless=False,
                handoff_manager=manager,
            ).run(artifact(), {"member_id": "77777"})
        )
        for _ in range(200):
            if manager.state is ControlState.HUMAN_CONTROL:
                break
            await asyncio.sleep(0)
        else:
            raise AssertionError("Replay did not enter human control")

        identity_before = await surface.session_identity()
        assert task.done() is False
        assert surface.closed is False
        surface.complete_manual_verification()
        intervention = manager.active_intervention
        assert intervention is not None
        await manager.resume(intervention.run_id)
        result = await task

        assert result.status is ReplayStatus.SUCCESS
        assert result.outputs == {
            "savings_balance": MoneyValue(
                currency="USD",
                amount=Decimal("450.00"),
            )
        }
        assert manager.state is ControlState.COMPLETED
        assert identity_before == surface.identity
        assert surface.closed is True
        assert surface.operations.count("start_session") == 1
        assert surface.operations.count("begin_human_control") == 1
        persisted = (
            tmp_path / result.run_id / "events.jsonl"
        ).read_text(encoding="utf-8")
        assert '"action":"HUMAN_CONTROL_STARTED"' in persisted
        assert '"actor":"HUMAN"' in persisted
        assert '"action":"TERMINAL"' in persisted

    asyncio.run(scenario())


def test_member_77777_abort_returns_typed_failure(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeReplaySurface()
        manager = HandoffManager(
            surface=surface,
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        )
        task = asyncio.create_task(
            ReplayEngine(
                surface=surface,
                policy_engine=PolicyEngine.default(),
                evidence_root=tmp_path,
                headless=False,
                handoff_manager=manager,
            ).run(artifact(), {"member_id": "77777"})
        )
        for _ in range(200):
            if manager.state is ControlState.HUMAN_CONTROL:
                break
            await asyncio.sleep(0)
        else:
            raise AssertionError("Replay did not enter human control")

        intervention = manager.active_intervention
        assert intervention is not None
        await manager.abort(intervention.run_id)
        result = await task

        assert result.status is ReplayStatus.FAILURE
        assert result.error_code is ReplayErrorCode.HUMAN_ABORTED
        assert result.failed_step == "submit_search"
        assert manager.state is ControlState.ABORTED
        assert surface.closed is True
        assert "click:View Savings Account" not in surface.operations

    asyncio.run(scenario())
