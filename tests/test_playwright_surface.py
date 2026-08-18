import asyncio
import json
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from computer_use_automation.capabilities import CapabilityCompiler
from computer_use_automation.capabilities.models import CapabilityArtifact
from computer_use_automation.discovery import (
    DiscoveryAction,
    DiscoveryAgent,
    DiscoveryDecision,
    DiscoveryRequest,
    DiscoveryState,
    LLMClient,
    LLMDecisionRequest,
)
from computer_use_automation.handoff import ControlState, HandoffManager
from computer_use_automation.replay import MoneyValue, ReplayEngine, ReplayStatus
from computer_use_automation.safety import PolicyConfig, PolicyEngine
from computer_use_automation.surface import (
    AttributeLocator,
    ClickRequest,
    ElementReferenceLocator,
    ExtractTextRequest,
    FillRequest,
    InspectTargetRequest,
    LabelLocator,
    LocatorTarget,
    NavigateRequest,
    ObserveRequest,
    PlaywrightSurfaceAdapter,
    RelativeLocator,
    RoleNameLocator,
    ScreenshotRequest,
    StartSessionRequest,
    TextLocator,
    WaitRequest,
)
from computer_use_automation.surface.errors import (
    AmbiguousLocatorError,
    LocatorNotFoundError,
    SurfaceOperationError,
)


GOAL = "Look up member {{member_id}} and return their current savings balance."


class GuidedFakeLLMClient(LLMClient):
    """Choose scripted actions while resolving refs from each real observation."""

    def __init__(self) -> None:
        self._plan = [
            (DiscoveryAction.CLICK, "Open Member Search"),
            (DiscoveryAction.FILL, "Member ID"),
            (DiscoveryAction.CLICK, "Search"),
            (DiscoveryAction.CLICK, "View Savings Account"),
            (DiscoveryAction.EXTRACT, "USD 12750.42"),
        ]
        self.calls = 0

    async def decide(self, request: LLMDecisionRequest) -> DiscoveryDecision:
        self.calls += 1
        if not self._plan:
            return DiscoveryDecision(
                action=DiscoveryAction.COMPLETE,
                decision_summary="The requested savings balance has been extracted.",
            )

        action, accessible_name = self._plan.pop(0)
        element = next(
            element
            for element in request.observation.elements
            if (
                element.accessible_name == accessible_name
                or element.text == accessible_name
            )
            and (
                action is DiscoveryAction.EXTRACT
                or element.interactive
            )
        )
        return DiscoveryDecision(
            action=action,
            temporary_element_ref=element.reference,
            value="12345" if action is DiscoveryAction.FILL else None,
            output_name=(
                "savings_balance"
                if action is DiscoveryAction.EXTRACT
                else None
            ),
            decision_summary=f"Use the visible {accessible_name} control.",
        )


@pytest.fixture(scope="module")
def live_bank_url() -> Iterator[str]:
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
                with urllib.request.urlopen(f"{base_url}/health", timeout=0.25) as reply:
                    if reply.status == 200:
                        break
            except OSError:
                time.sleep(0.05)
        else:
            pytest.fail("Timed out waiting for the mock bank test server")

        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_playwright_surface_completes_member_balance_flow(
    live_bank_url: str,
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        adapter = PlaywrightSurfaceAdapter()
        session = await adapter.start_session(StartSessionRequest(headless=True))
        assert session.engine == "chromium"

        try:
            navigation = await adapter.navigate(NavigateRequest(url=live_bank_url))
            assert navigation.status_code == 200

            home = await adapter.observe(ObserveRequest())
            assert "Member Services Home" in home.visible_text
            open_search = next(
                element
                for element in home.elements
                if element.accessible_name == "Open Member Search"
            )
            assert open_search.role == "link"
            assert open_search.reference.startswith("e")
            assert open_search.locator_candidates[0].strategy.value == "ROLE_NAME"
            assert "Member Services Home" in home.model_dump_json()

            inspection = await adapter.inspect_target(
                InspectTargetRequest(
                    target=LocatorTarget(
                        primary=ElementReferenceLocator(
                            reference=open_search.reference
                        )
                    )
                )
            )
            assert inspection.navigation_url == f"{live_bank_url}/members/search"

            open_result = await adapter.click(
                ClickRequest(
                    target=LocatorTarget(
                        primary=ElementReferenceLocator(
                            reference=open_search.reference
                        )
                    )
                )
            )
            assert open_result.match.used_fallback is False

            fill_result = await adapter.fill(
                FillRequest(
                    target=LocatorTarget(
                        primary=LabelLocator(label="Member ID"),
                        fallbacks=(
                            AttributeLocator(
                                tag="input",
                                attribute="name",
                                value="member_id",
                            ),
                        ),
                    ),
                    value="12345",
                )
            )
            assert fill_result.match.used_fallback is False

            search_result = await adapter.click(
                ClickRequest(
                    target=LocatorTarget(
                        primary=RoleNameLocator(
                            role="button",
                            name="Missing preferred button",
                        ),
                        fallbacks=(
                            RoleNameLocator(role="button", name="Search"),
                        ),
                    )
                )
            )
            assert search_result.match.used_fallback is True
            await adapter.wait(
                WaitRequest(
                    target=LocatorTarget(
                        primary=RoleNameLocator(
                            role="heading",
                            name="Member Details",
                        )
                    )
                )
            )

            member = await adapter.observe(ObserveRequest())
            assert "Test Member" in member.visible_text
            assert "Savings" in member.visible_text

            await adapter.click(
                ClickRequest(
                    target=LocatorTarget(
                        primary=RoleNameLocator(
                            role="link",
                            name="View Savings Account",
                        )
                    )
                )
            )
            balance = await adapter.extract_text(
                ExtractTextRequest(
                    target=LocatorTarget(
                        primary=RelativeLocator(
                            ancestor_role="row",
                            ancestor_name="Current balance",
                            target_role="cell",
                        ),
                        fallbacks=(TextLocator(text="USD 12750.42"),),
                    )
                )
            )
            assert balance.text == "USD 12750.42"
            assert balance.match.used_fallback is False

            screenshot = await adapter.screenshot(
                ScreenshotRequest(path=tmp_path / "savings-balance.png")
            )
            assert Path(screenshot.path).read_bytes().startswith(b"\x89PNG")

            current = await adapter.current_url()
            assert current.url.endswith("/members/12345/accounts/savings")

            with pytest.raises(AmbiguousLocatorError):
                await adapter.extract_text(
                    ExtractTextRequest(
                        target=LocatorTarget(
                            primary=RoleNameLocator(role="link", name="Home")
                        ),
                        timeout_ms=100,
                    )
                )

            with pytest.raises(LocatorNotFoundError):
                await adapter.extract_text(
                    ExtractTextRequest(
                        target=LocatorTarget(
                            primary=TextLocator(text="Definitely not present")
                        ),
                        timeout_ms=100,
                    )
                )
        finally:
            closed = await adapter.close()
            assert closed.closed is True

    asyncio.run(scenario())


def test_fake_llm_discovery_compiles_and_replays_on_real_surface(
    live_bank_url: str,
    tmp_path: Path,
) -> None:
    policy_payload = PolicyEngine.default().config.model_dump(mode="json")
    policy_payload["allowed_origins"] = [live_bank_url]
    policy = PolicyEngine(
        PolicyConfig.model_validate_json(json.dumps(policy_payload))
    )

    async def scenario() -> None:
        discovery_surface = PlaywrightSurfaceAdapter()
        llm = GuidedFakeLLMClient()
        request = DiscoveryRequest(
            goal_template=GOAL,
            target_url=live_bank_url,
            runtime_parameters={"member_id": "12345"},
            max_steps=10,
            timeout_seconds=30,
        )
        try:
            discovery = await DiscoveryAgent(
                surface=discovery_surface,
                llm_client=llm,
                policy_engine=policy,
                evidence_root=tmp_path / "discovery",
            ).run(request)
            assert discovery.state is DiscoveryState.COMPLETE
            assert discovery.outputs == {"savings_balance": "USD 12750.42"}
            assert llm.calls == 6

            artifact = CapabilityCompiler().compile(request, discovery)
            serialized = artifact.model_dump_json()
            assert "{{member_id}}" in serialized

            success = await ReplayEngine(
                surface=PlaywrightSurfaceAdapter(),
                policy_engine=policy,
                evidence_root=tmp_path / "replay-success",
            ).run(artifact, {"member_id": "12345"})
            assert success.status is ReplayStatus.SUCCESS
            assert success.outputs == {
                "savings_balance": MoneyValue(
                    currency="USD",
                    amount="12750.42",
                )
            }

            not_found = await ReplayEngine(
                surface=PlaywrightSurfaceAdapter(),
                policy_engine=policy,
                evidence_root=tmp_path / "replay-not-found",
            ).run(artifact, {"member_id": "99999"})
            assert not_found.status is ReplayStatus.BUSINESS_OUTCOME
            assert not_found.code == "MEMBER_NOT_FOUND"
        finally:
            await discovery_surface.close()

    asyncio.run(scenario())


def test_playwright_replay_success_and_member_not_found_business_outcome(
    live_bank_url: str,
    tmp_path: Path,
) -> None:
    fixture_path = (
        Path(__file__).parents[1]
        / "artifacts"
        / "development"
        / "get_member_savings_balance.json"
    )
    artifact_payload = fixture_path.read_text().replace(
        "http://127.0.0.1:8000",
        live_bank_url,
    )
    replay_artifact = CapabilityArtifact.model_validate_json(artifact_payload)
    policy_payload = PolicyEngine.default().config.model_dump(mode="json")
    policy_payload["allowed_origins"] = [live_bank_url]
    replay_policy = PolicyEngine(
        PolicyConfig.model_validate_json(json.dumps(policy_payload))
    )

    async def scenario() -> None:
        success = await ReplayEngine(
            surface=PlaywrightSurfaceAdapter(),
            policy_engine=replay_policy,
            evidence_root=tmp_path,
        ).run(replay_artifact, {"member_id": "12345"})
        assert success.status is ReplayStatus.SUCCESS
        assert success.outputs == {
            "savings_balance": MoneyValue(
                currency="USD",
                amount="12750.42",
            )
        }

        not_found = await ReplayEngine(
            surface=PlaywrightSurfaceAdapter(),
            policy_engine=replay_policy,
            evidence_root=tmp_path,
        ).run(replay_artifact, {"member_id": "99999"})
        assert not_found.status is ReplayStatus.BUSINESS_OUTCOME
        assert not_found.code == "MEMBER_NOT_FOUND"
        assert not_found.error_code is None

    asyncio.run(scenario())


def test_playwright_human_control_retains_browser_context_and_page(
    live_bank_url: str,
) -> None:
    async def scenario() -> None:
        adapter = PlaywrightSurfaceAdapter()
        await adapter.start_session(StartSessionRequest(headless=False))
        try:
            await adapter.navigate(
                NavigateRequest(url=f"{live_bank_url}/members/77777")
            )
            identity_before = await adapter.session_identity()
            assert identity_before.headless is False
            assert "Manual Verification Required" in (
                await adapter.observe(ObserveRequest())
            ).visible_text

            started = await adapter.begin_human_control()
            assert started.active is True
            assert started.session == identity_before
            with pytest.raises(SurfaceOperationError):
                await adapter.observe(ObserveRequest())

            ended = await adapter.end_human_control()
            identity_after = await adapter.session_identity()
            assert ended.active is False
            assert ended.session == identity_before
            assert identity_after == identity_before
        finally:
            await adapter.close()

    asyncio.run(scenario())


def test_playwright_replay_resumes_after_real_manual_action_in_same_page(
    live_bank_url: str,
    tmp_path: Path,
) -> None:
    fixture_path = (
        Path(__file__).parents[1]
        / "artifacts"
        / "development"
        / "get_member_savings_balance.json"
    )
    payload = json.loads(
        fixture_path.read_text().replace(
            "http://127.0.0.1:8000",
            live_bank_url,
        )
    )
    submit_search = next(
        step for step in payload["steps"] if step["id"] == "submit_search"
    )
    submit_search["expected_post_state"] = {
        "description": "The member details route was reached.",
        "condition": "URL_EQUALS",
        "expected_value_template": (
            f"{live_bank_url}/members/{{{{member_id}}}}"
        ),
    }
    replay_artifact = CapabilityArtifact.model_validate_json(json.dumps(payload))
    policy_payload = PolicyEngine.default().config.model_dump(mode="json")
    policy_payload["allowed_origins"] = [live_bank_url]
    policy = PolicyEngine(PolicyConfig.model_validate(policy_payload))

    async def scenario() -> None:
        adapter = PlaywrightSurfaceAdapter()
        manager = HandoffManager(
            surface=adapter,
            policy_engine=policy,
            evidence_root=tmp_path,
        )
        task = asyncio.create_task(
            ReplayEngine(
                surface=adapter,
                policy_engine=policy,
                evidence_root=tmp_path,
                headless=False,
                handoff_manager=manager,
            ).run(replay_artifact, {"member_id": "77777"})
        )
        for _ in range(400):
            if manager.state is ControlState.HUMAN_CONTROL:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("Replay did not enter human control")

        intervention = manager.active_intervention
        assert intervention is not None
        identity_before = intervention.session
        page = adapter._page  # test-only access: simulate the human on this page
        assert page is not None
        assert page.url == f"{live_bank_url}/members/77777"
        await page.get_by_role(
            "button",
            name="Complete Synthetic Verification",
        ).click()
        await page.wait_for_url(f"{live_bank_url}/members/77777")
        assert "Automation may resume" in await page.locator("body").inner_text()

        await manager.resume(intervention.run_id)
        result = await task

        assert result.status is ReplayStatus.SUCCESS
        assert result.outputs == {
            "savings_balance": MoneyValue(
                currency="USD",
                amount="450.00",
            )
        }
        assert manager.state is ControlState.COMPLETED
        events_path = tmp_path / result.run_id / "events.jsonl"
        events = [
            json.loads(line)
            for line in events_path.read_text(encoding="utf-8").splitlines()
        ]
        human_control = next(
            event for event in events if event["action"] == "HUMAN_CONTROL_STARTED"
        )
        resumed = next(
            event for event in events if event["action"] == "AUTOMATION_RESUMED"
        )
        assert human_control["result"]["session"] == identity_before.model_dump(
            mode="json"
        )
        assert resumed["result"]["session"] == identity_before.model_dump(
            mode="json"
        )
        assert any(
            event["actor"] == "HUMAN" and event["action"] == "CLICK"
            for event in events
        )

    asyncio.run(scenario())
