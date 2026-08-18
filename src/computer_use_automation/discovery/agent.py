"""Bounded observe/decide/policy/act orchestration for UI discovery."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from urllib.parse import urljoin
from uuid import uuid4

from computer_use_automation.discovery.llm import LLMClient
from computer_use_automation.discovery.models import (
    DiscoveryAction,
    DiscoveryActionRecord,
    DiscoveryDecision,
    DiscoveryElement,
    DiscoveryEvent,
    DiscoveryEventAction,
    DiscoveryEventType,
    DiscoveryObservation,
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryState,
    DiscoveryTarget,
    DiscoveryTargetStrategy,
    LLMDecisionRequest,
    ObservationSummary,
)
from computer_use_automation.observability import EvidenceLogger
from computer_use_automation.safety import (
    PolicyActionType,
    PolicyDecision,
    PolicyEngine,
    PolicyEvaluationRequest,
    Redactor,
    RiskClassification,
)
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
    Observation,
    ObserveRequest,
    RoleNameLocator,
    ScreenshotRequest,
    StartSessionRequest,
    TextLocator,
    WaitRequest,
)
from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.errors import SurfaceError
from computer_use_automation.surface.models import SemanticLocator


DiscoveryEventSink = Callable[[DiscoveryEvent], None]

_POLICY_ACTIONS = {
    DiscoveryAction.CLICK: PolicyActionType.CLICK,
    DiscoveryAction.FILL: PolicyActionType.FILL,
    DiscoveryAction.EXTRACT: PolicyActionType.EXTRACT_TEXT,
    DiscoveryAction.WAIT: PolicyActionType.WAIT,
}


class DiscoveryAgent:
    """Run a typed, policy-gated discovery loop without exposing Playwright."""

    def __init__(
        self,
        *,
        surface: SurfaceAdapter,
        llm_client: LLMClient,
        policy_engine: PolicyEngine,
        redactor: Redactor | None = None,
        event_sink: DiscoveryEventSink | None = None,
        evidence_root: str | Path = "runtime/discovery",
        evidence_logger: EvidenceLogger | None = None,
    ) -> None:
        self._surface = surface
        self._llm_client = llm_client
        self._policy = policy_engine
        self._redactor = redactor or Redactor()
        self._event_sink = event_sink
        self._evidence_logger = evidence_logger or EvidenceLogger(
            root=evidence_root,
            redactor=self._redactor,
        )

    async def run(self, request: DiscoveryRequest) -> DiscoveryResult:
        run_id = f"disc-{uuid4().hex}"
        events: list[DiscoveryEvent] = []
        action_records: list[DiscoveryActionRecord] = []
        outputs: dict[str, str] = {}
        session_id: str | None = None
        steps_completed = 0

        try:
            async with asyncio.timeout(request.timeout_seconds):
                target_url = str(request.target_url)
                navigation_policy = self._policy.evaluate(
                    PolicyEvaluationRequest(
                        action_type=PolicyActionType.NAVIGATE,
                        target_url=target_url,
                    )
                )
                if not navigation_policy.allowed:
                    self._emit(
                        events,
                        DiscoveryEvent(
                            run_id=run_id,
                            step=0,
                            timestamp=_now(),
                            event_type=DiscoveryEventType.ACTION,
                            decision_summary="Evaluate initial target navigation.",
                            proposed_action=DiscoveryEventAction.NAVIGATE,
                            policy_result=navigation_policy,
                        ),
                    )
                    return self._result(
                        run_id,
                        _policy_terminal_state(navigation_policy),
                        steps_completed,
                        outputs,
                        events,
                        session_id,
                    )

                session = await self._surface.start_session(
                    StartSessionRequest(headless=request.headless)
                )
                session_id = session.session_id
                navigation = await self._surface.navigate(
                    NavigateRequest(url=request.target_url)
                )
                self._emit(
                    events,
                    DiscoveryEvent(
                        run_id=run_id,
                        step=0,
                        timestamp=_now(),
                        event_type=DiscoveryEventType.ACTION,
                        decision_summary="Open the approved target application.",
                        proposed_action=DiscoveryEventAction.NAVIGATE,
                        policy_result=navigation_policy,
                        action_result=self._safe_result(
                            {
                                "session_id": session.session_id,
                                **navigation.model_dump(mode="json"),
                            }
                        ),
                    ),
                )

                for step in range(1, request.max_steps + 1):
                    current_url = (await self._surface.current_url()).url
                    observation_policy = self._policy.evaluate(
                        PolicyEvaluationRequest(
                            action_type=PolicyActionType.OBSERVE,
                            current_url=current_url,
                        )
                    )
                    if not observation_policy.allowed:
                        self._emit(
                            events,
                            DiscoveryEvent(
                                run_id=run_id,
                                step=step,
                                timestamp=_now(),
                                event_type=DiscoveryEventType.OBSERVATION,
                                decision_summary="Evaluate permission to observe current UI.",
                                proposed_action=DiscoveryEventAction.OBSERVE,
                                policy_result=observation_policy,
                            ),
                        )
                        return self._result(
                            run_id,
                            _policy_terminal_state(observation_policy),
                            steps_completed,
                            outputs,
                            events,
                            session_id,
                        )

                    surface_observation = await self._surface.observe(ObserveRequest())
                    observation = _compact_observation(surface_observation)
                    observation_summary = _summarize_observation(observation)
                    self._emit(
                        events,
                        DiscoveryEvent(
                            run_id=run_id,
                            step=step,
                            timestamp=_now(),
                            event_type=DiscoveryEventType.OBSERVATION,
                            observation_summary=observation_summary,
                            decision_summary="Observe compact semantic UI state.",
                            proposed_action=DiscoveryEventAction.OBSERVE,
                            policy_result=observation_policy,
                            action_result={"status": "observed"},
                        ),
                    )

                    raw_decision = await self._llm_client.decide(
                        LLMDecisionRequest(
                            run_id=run_id,
                            step=step,
                            goal=request.resolved_goal,
                            runtime_parameters=request.runtime_parameters,
                            observation=observation,
                            collected_output_names=tuple(outputs),
                        )
                    )
                    decision = DiscoveryDecision.model_validate(raw_decision)
                    steps_completed = step

                    if decision.action is DiscoveryAction.COMPLETE:
                        state = (
                            DiscoveryState.COMPLETE
                            if outputs
                            else DiscoveryState.DEAD_END
                        )
                        self._emit_terminal(
                            events,
                            run_id,
                            step,
                            observation_summary,
                            decision,
                            {"output_names": list(outputs)},
                        )
                        return self._result(
                            run_id,
                            state,
                            steps_completed,
                            outputs,
                            events,
                            session_id,
                            action_records=action_records,
                        )

                    if decision.action is DiscoveryAction.ESCALATE:
                        self._emit_terminal(
                            events,
                            run_id,
                            step,
                            observation_summary,
                            decision,
                            {"status": "human_escalation_requested"},
                        )
                        return self._result(
                            run_id,
                            DiscoveryState.ESCALATE,
                            steps_completed,
                            outputs,
                            events,
                            session_id,
                        )

                    if (
                        decision.temporary_element_ref is not None
                        and decision.temporary_element_ref
                        not in {element.reference for element in observation.elements}
                    ):
                        self._emit(
                            events,
                            DiscoveryEvent(
                                run_id=run_id,
                                step=step,
                                timestamp=_now(),
                                event_type=DiscoveryEventType.ACTION,
                                observation_summary=observation_summary,
                                decision_summary=self._safe_text(
                                    decision.decision_summary
                                ),
                                proposed_action=DiscoveryEventAction(
                                    decision.action.value
                                ),
                                action_result={
                                    "status": "dead_end",
                                    "reason": "temporary reference was not observed",
                                },
                            ),
                        )
                        return self._result(
                            run_id,
                            DiscoveryState.DEAD_END,
                            steps_completed,
                            outputs,
                            events,
                            session_id,
                        )

                    policy_action = _POLICY_ACTIONS[decision.action]
                    click_target_url = (
                        _click_target_url(decision, observation)
                        if decision.action is DiscoveryAction.CLICK
                        else None
                    )
                    if decision.action is DiscoveryAction.CLICK:
                        try:
                            inspection = await self._surface.inspect_target(
                                InspectTargetRequest(
                                    target=_surface_target(decision),
                                )
                            )
                            if inspection.navigation_url is not None:
                                click_target_url = inspection.navigation_url
                        except SurfaceError:
                            # The click itself reports resolution failures after the
                            # policy check; inspection must never become an action.
                            pass
                    action_policy = self._policy.evaluate(
                        PolicyEvaluationRequest(
                            action_type=policy_action,
                            current_url=observation.current_url,
                            target_url=click_target_url,
                        )
                    )
                    event_action = DiscoveryEventAction(decision.action.value)
                    if not action_policy.allowed:
                        self._emit(
                            events,
                            DiscoveryEvent(
                                run_id=run_id,
                                step=step,
                                timestamp=_now(),
                                event_type=DiscoveryEventType.ACTION,
                                observation_summary=observation_summary,
                                decision_summary=self._safe_text(
                                    decision.decision_summary
                                ),
                                proposed_action=event_action,
                                policy_result=action_policy,
                            ),
                        )
                        return self._result(
                            run_id,
                            _policy_terminal_state(action_policy),
                            steps_completed,
                            outputs,
                            events,
                            session_id,
                        )

                    if (
                        decision.action is DiscoveryAction.FILL
                        and decision.value
                        not in {str(value) for value in request.runtime_parameters.values()}
                    ):
                        self._emit(
                            events,
                            DiscoveryEvent(
                                run_id=run_id,
                                step=step,
                                timestamp=_now(),
                                event_type=DiscoveryEventType.ACTION,
                                observation_summary=observation_summary,
                                decision_summary=self._safe_text(
                                    decision.decision_summary
                                ),
                                proposed_action=event_action,
                                policy_result=action_policy,
                                action_result={
                                    "status": "dead_end",
                                    "reason": "fill value was not a declared runtime parameter",
                                },
                            ),
                        )
                        return self._result(
                            run_id,
                            DiscoveryState.DEAD_END,
                            steps_completed,
                            outputs,
                            events,
                            session_id,
                        )

                    action_result, result_url = await self._act(decision, outputs)
                    observed_element = None
                    if decision.temporary_element_ref is not None:
                        observed_element = next(
                            element
                            for element in observation.elements
                            if element.reference == decision.temporary_element_ref
                        )
                    action_records.append(
                        DiscoveryActionRecord(
                            step=step,
                            decision=decision,
                            source_url=observation.current_url,
                            result_url=result_url,
                            observed_element=observed_element,
                            timeout_ms=5_000,
                        )
                    )
                    self._emit(
                        events,
                        DiscoveryEvent(
                            run_id=run_id,
                            step=step,
                            timestamp=_now(),
                            event_type=DiscoveryEventType.ACTION,
                            observation_summary=observation_summary,
                            decision_summary=self._safe_text(
                                decision.decision_summary
                            ),
                            proposed_action=event_action,
                            policy_result=action_policy,
                            action_result=action_result,
                        ),
                    )
                return self._result(
                    run_id,
                    DiscoveryState.MAX_STEPS,
                    steps_completed,
                    outputs,
                    events,
                    session_id,
                )
        except TimeoutError:
            return self._result(
                run_id,
                DiscoveryState.TIMEOUT,
                steps_completed,
                outputs,
                events,
                session_id,
            )
        except Exception as error:
            safe_message = self._safe_text(str(error))[:900]
            failure_observation, evidence_paths = await self._capture_failure_evidence(
                run_id=run_id,
                step=steps_completed,
                events=events,
            )
            safe_error = f"{type(error).__name__}: {safe_message}"
            self._emit(
                events,
                DiscoveryEvent(
                    run_id=run_id,
                    step=steps_completed,
                    timestamp=_now(),
                    event_type=DiscoveryEventType.TERMINAL,
                    observation_summary=failure_observation,
                    decision_summary="Discovery stopped after a runtime failure.",
                    proposed_action=DiscoveryEventAction.FAILURE,
                    action_result=self._safe_result(
                        {
                            "status": "failure",
                            "error_code": type(error).__name__,
                            "safe_message": safe_error,
                            "evidence_paths": evidence_paths,
                        }
                    ),
                ),
            )
            return self._result(
                run_id,
                DiscoveryState.FAILURE,
                steps_completed,
                outputs,
                events,
                session_id,
                safe_error=safe_error,
                failure_observation=failure_observation,
                evidence_paths=evidence_paths,
            )

    async def _capture_failure_evidence(
        self,
        *,
        run_id: str,
        step: int,
        events: list[DiscoveryEvent],
    ) -> tuple[ObservationSummary | None, tuple[str, ...]]:
        try:
            current_url = (await self._surface.current_url()).url
        except Exception:
            return None, ()

        summary: ObservationSummary | None = None
        observe_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.OBSERVE,
                current_url=current_url,
            )
        )
        observe_result: dict[str, object] = {"status": "blocked"}
        if observe_policy.allowed:
            try:
                observation = _compact_observation(
                    await self._surface.observe(ObserveRequest())
                )
                summary = _summarize_observation(observation)
                observe_result = self._safe_result(
                    {
                        "status": "captured",
                        "current_url": observation.current_url,
                        "title": observation.title,
                        "visible_text_excerpt": observation.visible_text[:1_000],
                        "element_count": len(observation.elements),
                    }
                )
            except Exception as error:
                observe_result = {
                    "status": "failed",
                    "safe_error": self._safe_text(str(error))[:900],
                }
        self._emit(
            events,
            DiscoveryEvent(
                run_id=run_id,
                step=step,
                timestamp=_now(),
                event_type=DiscoveryEventType.OBSERVATION,
                observation_summary=summary,
                decision_summary="Capture compact failure-state context.",
                proposed_action=DiscoveryEventAction.OBSERVE,
                policy_result=observe_policy,
                action_result=observe_result,
            ),
        )

        screenshot_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.SCREENSHOT,
                current_url=current_url,
            )
        )
        paths: tuple[str, ...] = ()
        screenshot_result: dict[str, object] = {"status": "blocked"}
        if screenshot_policy.allowed:
            screenshot_path = self._evidence_logger.artifact_path(
                run_id,
                "screenshots",
                f"step-{step}-failure.png",
            )
            try:
                screenshot = await self._surface.screenshot(
                    ScreenshotRequest(path=screenshot_path)
                )
                paths = (screenshot.path,)
                screenshot_result = {
                    "status": "captured",
                    "evidence_paths": paths,
                    "bytes_written": screenshot.bytes_written,
                }
            except Exception as error:
                screenshot_result = {
                    "status": "failed",
                    "safe_error": self._safe_text(str(error))[:900],
                }
        self._emit(
            events,
            DiscoveryEvent(
                run_id=run_id,
                step=step,
                timestamp=_now(),
                event_type=DiscoveryEventType.ACTION,
                observation_summary=summary,
                decision_summary="Capture a failure screenshot for diagnosis.",
                proposed_action=DiscoveryEventAction.SCREENSHOT,
                policy_result=screenshot_policy,
                action_result=screenshot_result,
            ),
        )
        return summary, paths

    async def _act(
        self,
        decision: DiscoveryDecision,
        outputs: dict[str, str],
    ) -> tuple[dict[str, object], str]:
        if decision.action is DiscoveryAction.WAIT:
            assert decision.wait_ms is not None
            result = await self._surface.wait(
                WaitRequest(duration_ms=decision.wait_ms)
            )
            return self._safe_result(result.model_dump(mode="json")), result.current_url

        target = _surface_target(decision)
        if decision.action is DiscoveryAction.CLICK:
            result = await self._surface.click(ClickRequest(target=target))
            return self._safe_result(result.model_dump(mode="json")), result.current_url
        if decision.action is DiscoveryAction.FILL:
            assert decision.value is not None
            result = await self._surface.fill(
                FillRequest(target=target, value=decision.value)
            )
            return self._safe_result(result.model_dump(mode="json")), result.current_url
        if decision.action is DiscoveryAction.EXTRACT:
            assert decision.output_name is not None
            result = await self._surface.extract_text(
                ExtractTextRequest(target=target)
            )
            outputs[decision.output_name] = result.text
            return (
                self._safe_result(
                    {
                        "current_url": result.current_url,
                        "match": result.match.model_dump(mode="json"),
                        decision.output_name: result.text,
                    }
                ),
                result.current_url,
            )
        raise ValueError(f"Unsupported discovery action: {decision.action}")

    def _emit_terminal(
        self,
        events: list[DiscoveryEvent],
        run_id: str,
        step: int,
        observation_summary: ObservationSummary,
        decision: DiscoveryDecision,
        action_result: dict[str, object],
    ) -> None:
        self._emit(
            events,
            DiscoveryEvent(
                run_id=run_id,
                step=step,
                timestamp=_now(),
                event_type=DiscoveryEventType.TERMINAL,
                observation_summary=observation_summary,
                decision_summary=self._safe_text(decision.decision_summary),
                proposed_action=DiscoveryEventAction(decision.action.value),
                action_result=self._safe_result(action_result),
            ),
        )

    def _emit(
        self,
        events: list[DiscoveryEvent],
        event: DiscoveryEvent,
    ) -> None:
        events.append(event)
        self._evidence_logger.log_discovery_event(event)
        if self._event_sink is not None:
            self._event_sink(event)

    def _safe_text(self, value: str) -> str:
        return self._redactor.redact_text(value)

    def _safe_result(self, value: object) -> dict[str, object]:
        redacted = self._redactor.redact(value)
        if not isinstance(redacted, dict):
            raise TypeError("Discovery event action results must be mappings")
        return cast(dict[str, object], redacted)

    @staticmethod
    def _result(
        run_id: str,
        state: DiscoveryState,
        steps_completed: int,
        outputs: dict[str, str],
        events: list[DiscoveryEvent],
        session_id: str | None,
        safe_error: str | None = None,
        action_records: list[DiscoveryActionRecord] | None = None,
        failure_observation: ObservationSummary | None = None,
        evidence_paths: tuple[str, ...] = (),
    ) -> DiscoveryResult:
        return DiscoveryResult(
            run_id=run_id,
            state=state,
            steps_completed=steps_completed,
            outputs=dict(outputs),
            events=tuple(events),
            action_records=tuple(action_records or ()),
            session_id=session_id,
            safe_error=safe_error,
            failure_observation=failure_observation,
            evidence_paths=evidence_paths,
        )


def _surface_target(decision: DiscoveryDecision) -> LocatorTarget:
    if decision.temporary_element_ref is not None:
        locator: SemanticLocator = ElementReferenceLocator(
            reference=decision.temporary_element_ref
        )
    elif decision.semantic_target is not None:
        locator = _semantic_locator(decision.semantic_target)
    else:
        raise ValueError("Discovery action did not include a target")
    return LocatorTarget(primary=locator)


def _click_target_url(
    decision: DiscoveryDecision,
    observation: DiscoveryObservation,
) -> str | None:
    """Resolve a visible link destination so policy can block it before clicking."""

    href: str | None = None
    if decision.temporary_element_ref is not None:
        element = next(
            (
                candidate
                for candidate in observation.elements
                if candidate.reference == decision.temporary_element_ref
            ),
            None,
        )
        if element is not None:
            href = element.stable_attributes.get("href")
    elif (
        decision.semantic_target is not None
        and decision.semantic_target.strategy is DiscoveryTargetStrategy.ATTRIBUTE
        and decision.semantic_target.attribute == "href"
    ):
        href = decision.semantic_target.value

    if href is None or href.startswith("#"):
        return None
    return urljoin(observation.current_url, href)


def _semantic_locator(target: DiscoveryTarget) -> SemanticLocator:
    if target.strategy is DiscoveryTargetStrategy.ROLE_NAME:
        assert target.role is not None and target.name is not None
        assert target.exact is not None
        return RoleNameLocator(role=target.role, name=target.name, exact=target.exact)
    if target.strategy is DiscoveryTargetStrategy.LABEL:
        assert target.label is not None and target.exact is not None
        return LabelLocator(label=target.label, exact=target.exact)
    if target.strategy is DiscoveryTargetStrategy.ATTRIBUTE:
        assert target.attribute is not None and target.value is not None
        assert target.tag is not None
        return AttributeLocator(
            attribute=target.attribute,
            value=target.value,
            tag=target.tag,
        )
    if target.strategy is DiscoveryTargetStrategy.TEXT:
        assert target.text is not None and target.exact is not None
        return TextLocator(text=target.text, exact=target.exact)
    raise ValueError(f"Unsupported semantic target: {target.strategy}")


def _compact_observation(observation: Observation) -> DiscoveryObservation:
    elements: list[DiscoveryElement] = []
    for element in observation.elements[:80]:
        attributes = {
            key: value[:300]
            for key, value in list(sorted(element.stable_attributes.items()))[:12]
        }
        elements.append(
            DiscoveryElement(
                reference=element.reference,
                tag=element.tag[:100],
                interactive=element.interactive,
                role=_trim(element.role, 100),
                accessible_name=_trim(element.accessible_name, 300),
                label=_trim(element.label, 300),
                text=_trim(element.text, 500),
                stable_attributes=attributes,
            )
        )
    visible_text = observation.visible_text[:8_000]
    return DiscoveryObservation(
        current_url=observation.current_url,
        title=observation.title[:300],
        visible_text=visible_text,
        elements=tuple(elements),
        text_truncated=observation.text_truncated
        or len(observation.visible_text) > len(visible_text),
    )


def _summarize_observation(observation: DiscoveryObservation) -> ObservationSummary:
    return ObservationSummary(
        current_url=observation.current_url,
        title=observation.title,
        visible_text_characters=len(observation.visible_text),
        element_count=len(observation.elements),
        interactive_element_count=sum(
            element.interactive for element in observation.elements
        ),
    )


def _trim(value: str | None, length: int) -> str | None:
    return value[:length] if value is not None else None


def _policy_terminal_state(decision: PolicyDecision) -> DiscoveryState:
    if decision.classification is RiskClassification.REQUIRES_HUMAN:
        return DiscoveryState.ESCALATE
    return DiscoveryState.POLICY_BLOCKED


def _now() -> datetime:
    return datetime.now(UTC)
