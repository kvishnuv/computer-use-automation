"""Minimal same-session handoff coordinator for one live automation run."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from computer_use_automation.handoff.models import (
    ControlState,
    ControlTransition,
    Controller,
    HandoffResolution,
    HandoffResult,
    InterventionRequest,
)
from computer_use_automation.handoff.store import FilesystemHandoffStore
from computer_use_automation.observability import (
    CapabilityReference,
    EvidenceActor,
    EvidenceEvent,
    EvidenceLogger,
    RunMode,
)
from computer_use_automation.safety import (
    PolicyActionType,
    PolicyDecision,
    PolicyEngine,
    PolicyEvaluationRequest,
    Redactor,
    RiskClassification,
)
from computer_use_automation.surface import ObserveRequest, ScreenshotRequest
from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.models import (
    HumanInteractionEvent,
    Observation,
    SessionIdentityResult,
)


class HandoffStateError(RuntimeError):
    """Raised when an invalid control transition is requested."""


class HandoffSessionError(RuntimeError):
    """Raised when visible, same-session control cannot be guaranteed."""


class HandoffManager:
    """Pause one automation coroutine while a human uses its live surface."""

    def __init__(
        self,
        *,
        surface: SurfaceAdapter,
        policy_engine: PolicyEngine,
        evidence_root: str | Path = "runtime/handoff",
        evidence_logger: EvidenceLogger | None = None,
        redactor: Redactor | None = None,
        control_store: FilesystemHandoffStore | None = None,
        control_poll_interval_seconds: float = 0.25,
    ) -> None:
        self._surface = surface
        self._policy = policy_engine
        self._redactor = redactor or Redactor()
        self._logger = evidence_logger or EvidenceLogger(
            root=evidence_root,
            redactor=self._redactor,
        )
        self._state = ControlState.AUTOMATION_CONTROL
        self._history: list[ControlTransition] = []
        self._request: InterventionRequest | None = None
        self._resolution: HandoffResolution | None = None
        self._resolution_event = asyncio.Event()
        self._control_store = control_store
        self._control_poll_interval_seconds = max(
            0.05,
            min(control_poll_interval_seconds, 2.0),
        )

    @property
    def state(self) -> ControlState:
        return self._state

    @property
    def controller(self) -> Controller:
        if self._state in {
            ControlState.AUTOMATION_CONTROL,
            ControlState.RESUME_REQUESTED,
        }:
            return Controller.AUTOMATION
        if self._state is ControlState.HUMAN_CONTROL:
            return Controller.HUMAN
        return Controller.NONE

    @property
    def transitions(self) -> tuple[ControlTransition, ...]:
        return tuple(self._history)

    @property
    def active_intervention(self) -> InterventionRequest | None:
        if self._request is None:
            return None
        return self._request.model_copy(
            update={"current_controller": self.controller}
        )

    async def handle_if_required(
        self,
        *,
        run_id: str,
        goal_or_capability: str,
        current_step: str,
        capability_id: str | None = None,
        capability_version: str | None = None,
    ) -> HandoffResult | None:
        """Detect the deterministic fake-bank interstitial and block if present."""

        current_url = (await self._surface.current_url()).url
        capability = (
            CapabilityReference(id=capability_id, version=capability_version)
            if capability_id is not None and capability_version is not None
            else None
        )
        observe_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.OBSERVE,
                current_url=current_url,
            )
        )
        if not observe_policy.allowed:
            self._log(
                run_id=run_id,
                capability=capability,
                step=current_step,
                action="INTERVENTION_CHECK",
                actor=EvidenceActor.AUTOMATION,
                policy_decision=observe_policy,
                result={"triggered": False},
            )
            return None
        observation = await self._surface.observe(ObserveRequest())
        triggered = _manual_verification_visible(observation)
        self._log(
            run_id=run_id,
            capability=capability,
            step=current_step,
            action="INTERVENTION_CHECK",
            actor=EvidenceActor.AUTOMATION,
            target_summary=current_url,
            policy_decision=observe_policy,
            result={"triggered": triggered},
        )
        if not triggered:
            return None

        intervention_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.SIMULATED_IRREVERSIBLE,
                current_url=current_url,
            )
        )
        if intervention_policy.classification is not RiskClassification.REQUIRES_HUMAN:
            raise HandoffStateError(
                "The manual-verification trigger must require human control"
            )
        return await self.request_intervention(
            run_id=run_id,
            goal_or_capability=goal_or_capability,
            current_step=current_step,
            reason=intervention_policy.safe_description,
            observation=observation,
            policy_decision=intervention_policy,
            capability=capability,
        )

    async def request_intervention(
        self,
        *,
        run_id: str,
        goal_or_capability: str,
        current_step: str,
        reason: str,
        observation: Observation | None = None,
        policy_decision: PolicyDecision | None = None,
        capability: CapabilityReference | None = None,
    ) -> HandoffResult:
        if self._state is not ControlState.AUTOMATION_CONTROL:
            raise HandoffStateError("An intervention is already active or terminal")

        session_before = await self._surface.session_identity()
        if session_before.headless:
            raise HandoffSessionError(
                "Human control requires the existing browser to be headful"
            )
        current_url = (await self._surface.current_url()).url
        if observation is None:
            observe_policy = self._policy.evaluate(
                PolicyEvaluationRequest(
                    action_type=PolicyActionType.OBSERVE,
                    current_url=current_url,
                )
            )
            if not observe_policy.allowed:
                raise HandoffStateError("Policy blocked the intervention observation")
            observation = await self._surface.observe(ObserveRequest())

        self._transition(ControlState.PAUSED_FOR_HUMAN)
        self._log(
            run_id=run_id,
            capability=capability,
            step=current_step,
            action="PAUSE_AUTOMATION",
            actor=EvidenceActor.AUTOMATION,
            target_summary=reason,
            policy_decision=policy_decision,
            result={"state": self._state.value},
        )

        screenshot_path = await self._capture_screenshot(
            run_id=run_id,
            current_step=current_step,
            current_url=current_url,
            capability=capability,
        )
        safe_state = self._redactor.redact_text(
            " ".join(observation.visible_text.split())[:2_000]
        ) or "No visible state was available."
        self._request = InterventionRequest(
            run_id=run_id,
            goal_or_capability=self._redactor.redact_text(goal_or_capability),
            current_step=current_step,
            reason=self._redactor.redact_text(reason),
            safe_current_state=safe_state,
            screenshot_path=screenshot_path,
            timestamp=datetime.now(UTC),
            current_controller=Controller.NONE,
            session=session_before,
        )

        instrumentation_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.HUMAN_INSTRUMENTATION,
                current_url=current_url,
            )
        )
        if not instrumentation_policy.allowed:
            raise HandoffStateError("Policy blocked value-free human instrumentation")
        human_control = await self._surface.begin_human_control()
        if human_control.session != session_before:
            raise HandoffSessionError(
                "The surface changed browser, context, or page during handoff"
            )
        self._transition(ControlState.HUMAN_CONTROL)
        self._request = self._request.model_copy(
            update={"current_controller": Controller.HUMAN}
        )
        self._resolution = None
        self._resolution_event.clear()
        self._log(
            run_id=run_id,
            capability=capability,
            step=current_step,
            action="HUMAN_CONTROL_STARTED",
            actor=EvidenceActor.HUMAN,
            target_summary=safe_state,
            policy_decision=instrumentation_policy,
            result={
                "state": self._state.value,
                "session": session_before,
                "screenshot_path": screenshot_path,
            },
            evidence_paths=(screenshot_path,) if screenshot_path else (),
        )
        self._publish_control_state()

        await self._wait_for_resolution()
        resolution = self._resolution
        if resolution is None:
            raise HandoffStateError("Handoff resolution was signaled without a result")

        human_result = await self._surface.end_human_control()
        session_after = human_result.session
        if session_after != session_before:
            raise HandoffSessionError(
                "The live session identity changed during human control"
            )
        self._log_human_events(
            run_id=run_id,
            capability=capability,
            current_step=current_step,
            events=human_result.events,
        )

        if resolution is HandoffResolution.ABORTED:
            self._log(
                run_id=run_id,
                capability=capability,
                step=current_step,
                action="HANDOFF_ABORTED",
                actor=EvidenceActor.HUMAN,
                result={"state": self._state.value},
            )
            return HandoffResult(
                run_id=run_id,
                resolution=resolution,
                state=self._state,
                session_before=session_before,
                session_after=session_after,
                screenshot_path=screenshot_path,
                human_events=human_result.events,
            )

        revalidated_state = await self._revalidate_current_state(
            run_id=run_id,
            capability=capability,
            current_step=current_step,
        )
        self._transition(ControlState.AUTOMATION_CONTROL)
        self._publish_control_state()
        self._log(
            run_id=run_id,
            capability=capability,
            step=current_step,
            action="AUTOMATION_RESUMED",
            actor=EvidenceActor.AUTOMATION,
            target_summary=revalidated_state,
            result={"state": self._state.value, "session": session_after},
        )
        return HandoffResult(
            run_id=run_id,
            resolution=resolution,
            state=self._state,
            session_before=session_before,
            session_after=session_after,
            revalidated_state=revalidated_state,
            screenshot_path=screenshot_path,
            human_events=human_result.events,
        )

    async def resume(self, run_id: str) -> None:
        self._require_active_run(run_id)
        if self._state is not ControlState.HUMAN_CONTROL:
            raise HandoffStateError("Resume is only valid during human control")
        self._transition(ControlState.RESUME_REQUESTED)
        self._publish_control_state()
        self._resolution = HandoffResolution.RESUMED
        self._resolution_event.set()

    async def abort(self, run_id: str) -> None:
        self._require_active_run(run_id)
        if self._state not in {
            ControlState.PAUSED_FOR_HUMAN,
            ControlState.HUMAN_CONTROL,
            ControlState.RESUME_REQUESTED,
        }:
            raise HandoffStateError("Abort is not valid in the current control state")
        self._transition(ControlState.ABORTED)
        self._publish_control_state()
        self._resolution = HandoffResolution.ABORTED
        self._resolution_event.set()

    def mark_completed(self) -> None:
        if self._state is not ControlState.AUTOMATION_CONTROL:
            raise HandoffStateError("Only an automation-controlled run can complete")
        self._transition(ControlState.COMPLETED)
        self._publish_control_state()

    async def _wait_for_resolution(self) -> None:
        while not self._resolution_event.is_set():
            if self._control_store is not None and self._request is not None:
                resolution = self._control_store.consume_resolution(
                    self._request.run_id
                )
                if resolution is HandoffResolution.RESUMED:
                    await self.resume(self._request.run_id)
                    continue
                if resolution is HandoffResolution.ABORTED:
                    await self.abort(self._request.run_id)
                    continue
            try:
                await asyncio.wait_for(
                    self._resolution_event.wait(),
                    timeout=self._control_poll_interval_seconds,
                )
            except TimeoutError:
                continue

    def _publish_control_state(self) -> None:
        if self._control_store is None or self._request is None:
            return
        self._control_store.publish(
            self.active_intervention or self._request,
            self._state,
        )

    async def _capture_screenshot(
        self,
        *,
        run_id: str,
        current_step: str,
        current_url: str,
        capability: CapabilityReference | None,
    ) -> str | None:
        policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.SCREENSHOT,
                current_url=current_url,
            )
        )
        if not policy.allowed:
            return None
        safe_step = "".join(
            character if character.isalnum() or character in "-_" else "-"
            for character in current_step
        )
        path = self._logger.artifact_path(
            run_id,
            "screenshots",
            f"{safe_step}-intervention.png",
        )
        screenshot = await self._surface.screenshot(ScreenshotRequest(path=path))
        self._log(
            run_id=run_id,
            capability=capability,
            step=current_step,
            action="SCREENSHOT",
            actor=EvidenceActor.AUTOMATION,
            policy_decision=policy,
            result={"status": "captured"},
            evidence_paths=(screenshot.path,),
        )
        return screenshot.path

    async def _revalidate_current_state(
        self,
        *,
        run_id: str,
        capability: CapabilityReference | None,
        current_step: str,
    ) -> str:
        current_url = (await self._surface.current_url()).url
        policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.OBSERVE,
                current_url=current_url,
            )
        )
        if not policy.allowed:
            raise HandoffStateError("Policy blocked post-handoff revalidation")
        observation = await self._surface.observe(ObserveRequest())
        safe_state = self._redactor.redact_text(
            " ".join(observation.visible_text.split())[:2_000]
        ) or "No visible state was available."
        self._log(
            run_id=run_id,
            capability=capability,
            step=current_step,
            action="REVALIDATE_STATE",
            actor=EvidenceActor.AUTOMATION,
            target_summary=safe_state,
            policy_decision=policy,
            result={"status": "succeeded"},
        )
        return safe_state

    def _log_human_events(
        self,
        *,
        run_id: str,
        capability: CapabilityReference | None,
        current_step: str,
        events: tuple[HumanInteractionEvent, ...],
    ) -> None:
        for event in events:
            self._logger.log(
                EvidenceEvent(
                    timestamp=event.timestamp,
                    run_id=run_id,
                    mode=RunMode.HANDOFF,
                    capability=capability,
                    step=current_step,
                    action=event.event_type.value,
                    target_summary=event.target_summary,
                    result={"status": "observed"},
                    actor=EvidenceActor.HUMAN,
                )
            )

    def _log(
        self,
        *,
        run_id: str,
        capability: CapabilityReference | None,
        step: str,
        action: str,
        actor: EvidenceActor,
        target_summary: str | None = None,
        policy_decision: PolicyDecision | None = None,
        result: dict[str, object] | None = None,
        evidence_paths: tuple[str, ...] = (),
    ) -> None:
        self._logger.log(
            EvidenceEvent(
                run_id=run_id,
                mode=RunMode.HANDOFF,
                capability=capability,
                step=step,
                action=action,
                target_summary=(
                    target_summary[:500]
                    if target_summary is not None
                    else None
                ),
                policy_decision=policy_decision,
                result=result,
                actor=actor,
                evidence_paths=evidence_paths,
            )
        )

    def _require_active_run(self, run_id: str) -> None:
        if self._request is None or self._request.run_id != run_id:
            raise HandoffStateError("No matching intervention is active")

    def _transition(self, next_state: ControlState) -> None:
        allowed = {
            ControlState.AUTOMATION_CONTROL: {
                ControlState.PAUSED_FOR_HUMAN,
                ControlState.COMPLETED,
            },
            ControlState.PAUSED_FOR_HUMAN: {
                ControlState.HUMAN_CONTROL,
                ControlState.ABORTED,
            },
            ControlState.HUMAN_CONTROL: {
                ControlState.RESUME_REQUESTED,
                ControlState.ABORTED,
            },
            ControlState.RESUME_REQUESTED: {
                ControlState.AUTOMATION_CONTROL,
                ControlState.ABORTED,
            },
            ControlState.ABORTED: set(),
            ControlState.COMPLETED: set(),
        }
        if next_state not in allowed[self._state]:
            raise HandoffStateError(
                f"Invalid handoff transition: {self._state} -> {next_state}"
            )
        previous = self._state
        self._state = next_state
        self._history.append(
            ControlTransition(
                timestamp=datetime.now(UTC),
                previous_state=previous,
                next_state=next_state,
            )
        )


def _manual_verification_visible(observation: Observation) -> bool:
    return any(
        element.role == "dialog"
        and element.accessible_name is not None
        and "Manual Verification Required" in element.accessible_name
        for element in observation.elements
    ) or "Manual Verification Required" in observation.visible_text
