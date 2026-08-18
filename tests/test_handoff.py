import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx2 as httpx

from computer_use_automation.handoff import (
    ControlState,
    Controller,
    HandoffManager,
    HandoffResolution,
    create_operator_app,
)
from computer_use_automation.safety import PolicyEngine
from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.models import (
    ClickRequest,
    CloseResult,
    CurrentUrlResult,
    ExtractTextRequest,
    FillRequest,
    HumanControlResult,
    HumanInteractionEvent,
    HumanInteractionType,
    InspectTargetRequest,
    NavigateRequest,
    Observation,
    ObserveRequest,
    ScreenshotRequest,
    ScreenshotResult,
    SessionIdentityResult,
    SessionResult,
    StartSessionRequest,
    VisibleElement,
    WaitRequest,
)


LOCAL_BANK = "http://127.0.0.1:8000"
RUN_ID = "replay-0123456789abcdef0123456789abcdef"


class FakeHandoffSurface(SurfaceAdapter):
    def __init__(self, *, extra_visible_text: str = "") -> None:
        self.identity = SessionIdentityResult(
            session_id="session-one",
            browser_id="browser-one",
            context_id="context-one",
            page_id="page-one",
            headless=False,
        )
        self.human_control_active = False
        self.state = "interstitial"
        self.closed = False
        self.automation_operations: list[str] = []
        self.extra_visible_text = extra_visible_text

    async def start_session(self, request: StartSessionRequest) -> SessionResult:
        return SessionResult(session_id="session-one", headless=request.headless)

    async def navigate(self, request: NavigateRequest):
        raise AssertionError("Handoff must not navigate the browser")

    async def click(self, request: ClickRequest):
        self.automation_operations.append("click")
        raise AssertionError("Automation acted while human control was active")

    async def inspect_target(self, request: InspectTargetRequest):
        raise AssertionError("Handoff must not inspect automation targets")

    async def fill(self, request: FillRequest):
        self.automation_operations.append("fill")
        raise AssertionError("Automation acted while human control was active")

    async def extract_text(self, request: ExtractTextRequest):
        raise AssertionError("Handoff must not extract account values")

    async def wait(self, request: WaitRequest):
        raise AssertionError("Handoff must not issue an automation wait")

    async def observe(self, request: ObserveRequest) -> Observation:
        if self.state == "interstitial":
            text = (
                "Manual Verification Required Synthetic training record "
                "Automated processing cannot continue from this screen."
                + self.extra_visible_text
            )
            elements = (
                VisibleElement(
                    reference="e1",
                    tag="section",
                    interactive=False,
                    role="dialog",
                    accessible_name="Manual Verification Required",
                    text=text,
                ),
            )
        else:
            text = "Member Details Synthetic Review Member Checking Savings"
            elements = (
                VisibleElement(
                    reference="e1",
                    tag="h1",
                    interactive=False,
                    role="heading",
                    accessible_name="Member Details",
                    text="Member Details",
                ),
            )
        return Observation(
            current_url=f"{LOCAL_BANK}/members/77777",
            title="Manual Verification Required",
            visible_text=text,
            elements=elements,
            captured_at=datetime.now(UTC),
        )

    async def screenshot(self, request: ScreenshotRequest) -> ScreenshotResult:
        request.path.parent.mkdir(parents=True, exist_ok=True)
        request.path.write_bytes(b"synthetic handoff screenshot")
        return ScreenshotResult(
            path=str(request.path),
            bytes_written=request.path.stat().st_size,
            current_url=(await self.current_url()).url,
        )

    async def current_url(self) -> CurrentUrlResult:
        return CurrentUrlResult(url=f"{LOCAL_BANK}/members/77777")

    async def session_identity(self) -> SessionIdentityResult:
        return self.identity

    async def begin_human_control(self) -> HumanControlResult:
        self.human_control_active = True
        return HumanControlResult(active=True, session=self.identity)

    async def end_human_control(self) -> HumanControlResult:
        self.human_control_active = False
        return HumanControlResult(
            active=False,
            session=self.identity,
            events=(
                HumanInteractionEvent(
                    timestamp=datetime.now(UTC),
                    event_type=HumanInteractionType.CLICK,
                    target_summary=(
                        "button name=Complete Synthetic Verification"
                    ),
                ),
                HumanInteractionEvent(
                    timestamp=datetime.now(UTC),
                    event_type=HumanInteractionType.INPUT,
                    target_summary="input name=Operator note",
                ),
            ),
        )

    async def close(self) -> CloseResult:
        self.closed = True
        return CloseResult(closed=True)

    def complete_manual_verification(self) -> None:
        if not self.human_control_active:
            raise AssertionError("Only the human-controlled interval may change the page")
        self.state = "member"


async def _wait_for_human_control(manager: HandoffManager) -> None:
    for _ in range(100):
        if manager.state is ControlState.HUMAN_CONTROL:
            return
        await asyncio.sleep(0)
    raise AssertionError("Handoff did not reach HUMAN_CONTROL")


def test_resume_transfers_control_and_retains_session_identity(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeHandoffSurface()
        manager = HandoffManager(
            surface=surface,
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        )
        task = asyncio.create_task(
            manager.handle_if_required(
                run_id=RUN_ID,
                goal_or_capability="get_member_savings_balance version 0.1.0",
                current_step="submit_search",
                capability_id="get_member_savings_balance",
                capability_version="0.1.0",
            )
        )
        await _wait_for_human_control(manager)

        request = manager.active_intervention
        assert request is not None
        assert request.run_id == RUN_ID
        assert request.goal_or_capability == (
            "get_member_savings_balance version 0.1.0"
        )
        assert request.current_step == "submit_search"
        assert "requires operator approval" in request.reason
        assert "Manual Verification Required" in request.safe_current_state
        assert request.timestamp.tzinfo is not None
        assert request.current_controller is Controller.HUMAN
        assert request.session == surface.identity
        assert request.screenshot_path is not None
        assert Path(request.screenshot_path).exists()
        assert task.done() is False
        assert surface.automation_operations == []

        surface.complete_manual_verification()
        await manager.resume(RUN_ID)
        assert manager.state is ControlState.RESUME_REQUESTED
        result = await task

        assert result is not None
        assert result.resolution is HandoffResolution.RESUMED
        assert result.state is ControlState.AUTOMATION_CONTROL
        assert result.session_before == result.session_after == surface.identity
        assert "Member Details" in (result.revalidated_state or "")
        assert surface.closed is False
        assert surface.human_control_active is False
        assert [transition.next_state for transition in manager.transitions] == [
            ControlState.PAUSED_FOR_HUMAN,
            ControlState.HUMAN_CONTROL,
            ControlState.RESUME_REQUESTED,
            ControlState.AUTOMATION_CONTROL,
        ]

        events_path = tmp_path / RUN_ID / "events.jsonl"
        events = [
            json.loads(line)
            for line in events_path.read_text(encoding="utf-8").splitlines()
        ]
        human_events = [event for event in events if event["actor"] == "HUMAN"]
        assert any(event["action"] == "CLICK" for event in human_events)
        assert any(event["action"] == "INPUT" for event in human_events)
        assert all("value" not in (event["result"] or {}) for event in human_events)
        persisted = events_path.read_text(encoding="utf-8")
        assert "typed value" not in persisted

    asyncio.run(scenario())


def test_abort_terminates_handoff_without_replacing_session(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeHandoffSurface()
        manager = HandoffManager(
            surface=surface,
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        )
        task = asyncio.create_task(
            manager.handle_if_required(
                run_id=RUN_ID,
                goal_or_capability="get_member_savings_balance version 0.1.0",
                current_step="submit_search",
            )
        )
        await _wait_for_human_control(manager)

        await manager.abort(RUN_ID)
        result = await task

        assert result is not None
        assert result.resolution is HandoffResolution.ABORTED
        assert result.state is ControlState.ABORTED
        assert result.session_before == result.session_after == surface.identity
        assert surface.closed is False
        assert surface.automation_operations == []
        assert manager.transitions[-1].next_state is ControlState.ABORTED

    asyncio.run(scenario())


def test_long_intervention_state_is_bounded_in_evidence(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeHandoffSurface(extra_visible_text=" detail" * 400)
        manager = HandoffManager(
            surface=surface,
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        )
        task = asyncio.create_task(
            manager.handle_if_required(
                run_id=RUN_ID,
                goal_or_capability="get_member_savings_balance version 0.1.0",
                current_step="submit_search",
                capability_id="get_member_savings_balance",
                capability_version="0.1.0",
            )
        )
        await _wait_for_human_control(manager)
        request = manager.active_intervention
        assert request is not None
        assert len(request.safe_current_state) > 500

        await manager.abort(RUN_ID)
        await task

        events = [
            json.loads(line)
            for line in (tmp_path / RUN_ID / "events.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        assert all(
            len(event["target_summary"]) <= 500
            for event in events
            if event["target_summary"] is not None
        )

    asyncio.run(scenario())


def test_operator_console_displays_intervention_and_resumes(tmp_path) -> None:
    async def scenario() -> None:
        surface = FakeHandoffSurface()
        manager = HandoffManager(
            surface=surface,
            policy_engine=PolicyEngine.default(),
            evidence_root=tmp_path,
        )
        handoff_task = asyncio.create_task(
            manager.handle_if_required(
                run_id=RUN_ID,
                goal_or_capability="get_member_savings_balance version 0.1.0",
                current_step="submit_search",
            )
        )
        await _wait_for_human_control(manager)
        app = create_operator_app(manager)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://operator.test",
        ) as client:
            page = await client.get(f"/operator/runs/{RUN_ID}")
            assert page.status_code == 200
            assert RUN_ID in page.text
            assert "get_member_savings_balance" in page.text
            assert "Resume Automation" in page.text
            assert "Abort Run" in page.text
            screenshot = await client.get(
                f"/operator/runs/{RUN_ID}/screenshot"
            )
            assert screenshot.status_code == 200
            surface.complete_manual_verification()
            response = await client.post(
                f"/operator/runs/{RUN_ID}/resume",
                follow_redirects=False,
            )
            assert response.status_code == 303

        result = await handoff_task
        assert result is not None
        assert result.resolution is HandoffResolution.RESUMED

    asyncio.run(scenario())
