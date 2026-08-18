import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from computer_use_automation.discovery import (
    DiscoveryAction,
    DiscoveryAgent,
    DiscoveryDecision,
    DiscoveryEventAction,
    DiscoveryRequest,
    DiscoveryState,
    DiscoveryTarget,
    DiscoveryTargetStrategy,
    LLMClient,
    LLMDecisionRequest,
)
from computer_use_automation.safety import (
    PolicyConfig,
    PolicyEngine,
    RiskClassification,
)
from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.models import (
    ClickRequest,
    CloseResult,
    CurrentUrlResult,
    ExtractTextRequest,
    ExtractTextResult,
    FillRequest,
    InspectTargetRequest,
    LocatorMatch,
    NavigateRequest,
    NavigationResult,
    Observation,
    ObserveRequest,
    ScreenshotRequest,
    ScreenshotResult,
    SessionResult,
    StartSessionRequest,
    SurfaceActionResult,
    TargetInspectionResult,
    VisibleElement,
    WaitRequest,
    WaitResult,
)


LOCAL_BANK = "http://127.0.0.1:8000"
GOAL = "Look up member {{member_id}} and return their current savings balance."


class FakeLLMClient(LLMClient):
    def __init__(self, decisions: list[DiscoveryDecision | dict[str, object]]) -> None:
        self._decisions = list(decisions)
        self.requests: list[LLMDecisionRequest] = []

    async def decide(self, request: LLMDecisionRequest) -> DiscoveryDecision:
        self.requests.append(request)
        if not self._decisions:
            raise AssertionError("FakeLLMClient ran out of scripted decisions")
        return self._decisions.pop(0)  # type: ignore[return-value]


class FakeSurfaceAdapter(SurfaceAdapter):
    def __init__(
        self,
        *,
        observe_delay: float = 0.0,
        member_search_href: str = "/members/search",
    ) -> None:
        self.observe_delay = observe_delay
        self.member_search_href = member_search_href
        self.started = False
        self.closed = False
        self.url = LOCAL_BANK + "/"
        self.operations: list[str] = []

    async def start_session(self, request: StartSessionRequest) -> SessionResult:
        self.started = True
        self.operations.append("start_session")
        return SessionResult(
            session_id="fake-session-1",
            engine="chromium",
            headless=request.headless,
        )

    async def navigate(self, request: NavigateRequest) -> NavigationResult:
        self.url = str(request.url)
        self.operations.append("navigate")
        return NavigationResult(url=self.url, title="Fake Bank", status_code=200)

    async def observe(self, request: ObserveRequest) -> Observation:
        if self.observe_delay:
            await asyncio.sleep(self.observe_delay)
        self.operations.append("observe")
        return Observation(
            current_url=self.url,
            title="Northstar Member Services",
            visible_text=(
                "Member Services Home Member Search Test Member Savings "
                "Current balance USD 12750.42"
            ),
            elements=(
                VisibleElement(
                    reference="e1",
                    tag="a",
                    interactive=True,
                    role="link",
                    accessible_name="Open Member Search",
                    text="Open Member Search",
                    stable_attributes={"href": self.member_search_href},
                ),
                VisibleElement(
                    reference="e2",
                    tag="input",
                    interactive=True,
                    role="textbox",
                    accessible_name="Member ID",
                    label="Member ID",
                    stable_attributes={"name": "member_id"},
                ),
                VisibleElement(
                    reference="e3",
                    tag="button",
                    interactive=True,
                    role="button",
                    accessible_name="Search",
                    text="Search",
                    stable_attributes={"type": "submit"},
                ),
                VisibleElement(
                    reference="e4",
                    tag="a",
                    interactive=True,
                    role="link",
                    accessible_name="View Savings Account",
                    text="View Savings Account",
                    stable_attributes={
                        "href": "/members/12345/accounts/savings"
                    },
                ),
                VisibleElement(
                    reference="e5",
                    tag="td",
                    interactive=False,
                    role="cell",
                    accessible_name="USD 12750.42",
                    text="USD 12750.42",
                ),
            ),
            captured_at=datetime.now(UTC),
        )

    async def click(self, request: ClickRequest) -> SurfaceActionResult:
        reference = getattr(request.target.primary, "reference", None)
        self.operations.append(f"click:{reference}")
        if reference == "e1":
            self.url = f"{LOCAL_BANK}/members/search"
        elif reference == "e3":
            self.url = f"{LOCAL_BANK}/members/12345"
        elif reference == "e4":
            self.url = f"{LOCAL_BANK}/members/12345/accounts/savings"
        return SurfaceActionResult(
            operation="click",
            current_url=self.url,
            match=_match(request.target.primary),
        )

    async def inspect_target(
        self,
        request: InspectTargetRequest,
    ) -> TargetInspectionResult:
        locator = request.target.primary
        reference = getattr(locator, "reference", None)
        navigation_url = None
        if reference == "e1" or (
            getattr(locator, "role", None) == "link"
            and getattr(locator, "name", None) == "Open Member Search"
        ):
            navigation_url = self.member_search_href
        elif reference == "e3":
            navigation_url = "/members/search"
        elif reference == "e4":
            navigation_url = "/members/12345/accounts/savings"
        if navigation_url is not None and navigation_url.startswith("/"):
            navigation_url = f"{LOCAL_BANK}{navigation_url}"
        return TargetInspectionResult(
            current_url=self.url,
            match=_match(locator),
            navigation_url=navigation_url,
        )

    async def fill(self, request: FillRequest) -> SurfaceActionResult:
        reference = getattr(request.target.primary, "reference", None)
        self.operations.append(f"fill:{reference}:{request.value}")
        return SurfaceActionResult(
            operation="fill",
            current_url=self.url,
            match=_match(request.target.primary),
        )

    async def extract_text(self, request: ExtractTextRequest) -> ExtractTextResult:
        reference = getattr(request.target.primary, "reference", None)
        self.operations.append(f"extract:{reference}")
        return ExtractTextResult(
            text="USD 12750.42",
            current_url=self.url,
            match=_match(request.target.primary),
        )

    async def wait(self, request: WaitRequest) -> WaitResult:
        self.operations.append(f"wait:{request.duration_ms}")
        return WaitResult(current_url=self.url, waited_ms=request.duration_ms)

    async def screenshot(self, request: ScreenshotRequest) -> ScreenshotResult:
        request.path.parent.mkdir(parents=True, exist_ok=True)
        request.path.write_bytes(b"synthetic screenshot")
        self.operations.append("screenshot")
        return ScreenshotResult(
            path=str(request.path),
            bytes_written=1,
            current_url=self.url,
        )

    async def current_url(self) -> CurrentUrlResult:
        return CurrentUrlResult(url=self.url)

    async def close(self) -> CloseResult:
        self.closed = True
        self.operations.append("close")
        return CloseResult(closed=True)


def _match(locator: object) -> LocatorMatch:
    return LocatorMatch(
        locator=locator,  # type: ignore[arg-type]
        candidate_index=0,
        used_fallback=False,
    )


def _request(**changes: object) -> DiscoveryRequest:
    values: dict[str, object] = {
        "goal_template": GOAL,
        "target_url": LOCAL_BANK,
        "runtime_parameters": {"member_id": "12345"},
        "max_steps": 10,
        "timeout_seconds": 5.0,
    }
    values.update(changes)
    return DiscoveryRequest.model_validate(values)


def _decision(
    action: DiscoveryAction,
    *,
    reference: str | None = None,
    value: str | None = None,
    output_name: str | None = None,
    wait_ms: int | None = None,
) -> DiscoveryDecision:
    return DiscoveryDecision(
        action=action,
        temporary_element_ref=reference,
        value=value,
        output_name=output_name,
        wait_ms=wait_ms,
        decision_summary=f"Select the next visible {action.value.lower()} action.",
    )


def test_successful_discovery_action_sequence_uses_injected_fake_llm() -> None:
    async def scenario() -> None:
        llm = FakeLLMClient(
            [
                _decision(DiscoveryAction.CLICK, reference="e1"),
                _decision(DiscoveryAction.FILL, reference="e2", value="12345"),
                _decision(DiscoveryAction.CLICK, reference="e3"),
                _decision(DiscoveryAction.CLICK, reference="e4"),
                _decision(
                    DiscoveryAction.EXTRACT,
                    reference="e5",
                    output_name="savings_balance",
                ),
                _decision(DiscoveryAction.COMPLETE),
            ]
        )
        surface = FakeSurfaceAdapter()
        emitted = []
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=llm,
            policy_engine=PolicyEngine.default(),
            event_sink=emitted.append,
        ).run(_request())

        assert result.state is DiscoveryState.COMPLETE
        assert result.outputs == {"savings_balance": "USD 12750.42"}
        assert result.steps_completed == 6
        assert len(llm.requests) == 6
        assert llm.requests[0].goal == (
            "Look up member 12345 and return their current savings balance."
        )
        assert surface.operations == [
            "start_session",
            "navigate",
            "observe",
            "click:e1",
            "observe",
            "fill:e2:12345",
            "observe",
            "click:e3",
            "observe",
            "click:e4",
            "observe",
            "extract:e5",
            "observe",
        ]
        assert surface.closed is False
        assert tuple(emitted) == result.events
        assert len(result.action_records) == 5
        assert [
            record.decision.action for record in result.action_records
        ] == [
            DiscoveryAction.CLICK,
            DiscoveryAction.FILL,
            DiscoveryAction.CLICK,
            DiscoveryAction.CLICK,
            DiscoveryAction.EXTRACT,
        ]

        policy_events = [
            event for event in result.events if event.policy_result is not None
        ]
        assert policy_events
        assert all(
            event.policy_result.classification is RiskClassification.SAFE
            for event in policy_events
            if event.policy_result is not None
        )
        extract_event = next(
            event
            for event in result.events
            if event.proposed_action is DiscoveryEventAction.EXTRACT
        )
        assert extract_event.action_result is not None
        assert extract_event.action_result["savings_balance"] == "[REDACTED]"

    asyncio.run(scenario())


def test_discovery_failure_captures_state_screenshot_and_jsonl(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeSurfaceAdapter()
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=FakeLLMClient(
                [{"action": "CLICK", "decision_summary": "Missing target."}]
            ),
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        ).run(_request())

        assert result.state is DiscoveryState.FAILURE
        assert result.failure_observation is not None
        assert result.failure_observation.current_url == LOCAL_BANK + "/"
        assert len(result.evidence_paths) == 1
        assert Path(result.evidence_paths[0]).exists()
        assert "screenshot" in surface.operations
        log_path = tmp_path / result.run_id / "events.jsonl"
        events = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        assert events[-1]["action"] == "FAILURE"
        assert events[-1]["error_code"] == "ValidationError"
        assert events[-1]["evidence_paths"] == list(result.evidence_paths)
        assert any(event["action"] == "SCREENSHOT" for event in events)

    asyncio.run(scenario())


def test_model_response_validation_rejects_invalid_action_shape() -> None:
    with pytest.raises(ValidationError):
        DiscoveryDecision(
            action=DiscoveryAction.FILL,
            value="12345",
            decision_summary="Fill without a target.",
        )

    with pytest.raises(ValidationError):
        DiscoveryDecision(
            action=DiscoveryAction.EXTRACT,
            temporary_element_ref="e1",
            output_name="api_key",
            decision_summary="Extract a prohibited sensitive output.",
        )

    async def scenario() -> None:
        llm = FakeLLMClient(
            [
                {
                    "action": "CLICK",
                    "decision_summary": "Click without a target.",
                }
            ]
        )
        result = await DiscoveryAgent(
            surface=FakeSurfaceAdapter(),
            llm_client=llm,
            policy_engine=PolicyEngine.default(),
        ).run(_request())
        assert result.state is DiscoveryState.FAILURE
        assert result.safe_error is not None
        assert result.safe_error.startswith("ValidationError:")

    asyncio.run(scenario())


def test_fill_rejects_values_not_declared_as_runtime_parameters() -> None:
    async def scenario() -> None:
        surface = FakeSurfaceAdapter()
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=FakeLLMClient(
                [
                    _decision(
                        DiscoveryAction.FILL,
                        reference="e2",
                        value="undeclared-value",
                    )
                ]
            ),
            policy_engine=PolicyEngine.default(),
        ).run(_request())

        assert result.state is DiscoveryState.DEAD_END
        assert not any(operation.startswith("fill:") for operation in surface.operations)

    asyncio.run(scenario())


def test_discovery_stops_at_max_steps() -> None:
    async def scenario() -> None:
        llm = FakeLLMClient(
            [
                _decision(DiscoveryAction.WAIT, wait_ms=0),
                _decision(DiscoveryAction.WAIT, wait_ms=0),
            ]
        )
        result = await DiscoveryAgent(
            surface=FakeSurfaceAdapter(),
            llm_client=llm,
            policy_engine=PolicyEngine.default(),
        ).run(_request(max_steps=2))

        assert result.state is DiscoveryState.MAX_STEPS
        assert result.steps_completed == 2

    asyncio.run(scenario())


def test_discovery_timeout_is_a_typed_stopping_state() -> None:
    async def scenario() -> None:
        result = await DiscoveryAgent(
            surface=FakeSurfaceAdapter(observe_delay=0.05),
            llm_client=FakeLLMClient([_decision(DiscoveryAction.COMPLETE)]),
            policy_engine=PolicyEngine.default(),
        ).run(_request(timeout_seconds=0.01))

        assert result.state is DiscoveryState.TIMEOUT
        assert result.safe_error is None

    asyncio.run(scenario())


def test_blocked_navigation_never_reaches_surface_or_llm() -> None:
    async def scenario() -> None:
        surface = FakeSurfaceAdapter()
        llm = FakeLLMClient([_decision(DiscoveryAction.COMPLETE)])
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=llm,
            policy_engine=PolicyEngine.default(),
        ).run(_request(target_url="https://example.test/"))

        assert result.state is DiscoveryState.POLICY_BLOCKED
        assert surface.operations == []
        assert llm.requests == []
        assert result.events[0].policy_result is not None
        assert result.events[0].policy_result.allowed is False

    asyncio.run(scenario())


def test_blocked_model_action_never_reaches_surface() -> None:
    async def scenario() -> None:
        policy_payload = PolicyEngine.default().config.model_dump(mode="json")
        policy_payload["action_rules"]["CLICK"] = {
            "classification": "BLOCKED",
            "description": "Clicks are disabled for this discovery test policy.",
        }
        surface = FakeSurfaceAdapter()
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=FakeLLMClient(
                [_decision(DiscoveryAction.CLICK, reference="e1")]
            ),
            policy_engine=PolicyEngine(PolicyConfig.model_validate(policy_payload)),
        ).run(_request())

        assert result.state is DiscoveryState.POLICY_BLOCKED
        assert "click:e1" not in surface.operations
        assert result.events[-1].policy_result is not None
        assert result.events[-1].policy_result.allowed is False

    asyncio.run(scenario())


def test_external_link_click_is_blocked_before_surface_execution() -> None:
    async def scenario() -> None:
        surface = FakeSurfaceAdapter(member_search_href="https://example.test/")
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=FakeLLMClient(
                [_decision(DiscoveryAction.CLICK, reference="e1")]
            ),
            policy_engine=PolicyEngine.default(),
        ).run(_request())

        assert result.state is DiscoveryState.POLICY_BLOCKED
        assert "click:e1" not in surface.operations
        assert result.events[-1].policy_result is not None
        assert result.events[-1].policy_result.allowed is False

    asyncio.run(scenario())


def test_semantic_external_link_click_is_blocked_after_target_inspection() -> None:
    async def scenario() -> None:
        surface = FakeSurfaceAdapter(member_search_href="https://example.test/")
        decision = DiscoveryDecision(
            action=DiscoveryAction.CLICK,
            semantic_target=DiscoveryTarget(
                strategy=DiscoveryTargetStrategy.ROLE_NAME,
                role="link",
                name="Open Member Search",
                exact=True,
            ),
            decision_summary="Open the visible member search link.",
        )
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=FakeLLMClient([decision]),
            policy_engine=PolicyEngine.default(),
        ).run(_request())

        assert result.state is DiscoveryState.POLICY_BLOCKED
        assert not any(operation.startswith("click:") for operation in surface.operations)
        assert result.events[-1].policy_result is not None
        assert result.events[-1].policy_result.allowed is False

    asyncio.run(scenario())


def test_model_requested_escalation_keeps_live_session_open() -> None:
    async def scenario() -> None:
        surface = FakeSurfaceAdapter()
        result = await DiscoveryAgent(
            surface=surface,
            llm_client=FakeLLMClient(
                [_decision(DiscoveryAction.ESCALATE)]
            ),
            policy_engine=PolicyEngine.default(),
        ).run(_request())

        assert result.state is DiscoveryState.ESCALATE
        assert result.session_id == "fake-session-1"
        assert surface.started is True
        assert surface.closed is False

    asyncio.run(scenario())


def test_complete_without_an_extracted_output_is_a_dead_end() -> None:
    async def scenario() -> None:
        result = await DiscoveryAgent(
            surface=FakeSurfaceAdapter(),
            llm_client=FakeLLMClient([_decision(DiscoveryAction.COMPLETE)]),
            policy_engine=PolicyEngine.default(),
        ).run(_request())

        assert result.state is DiscoveryState.DEAD_END

    asyncio.run(scenario())
