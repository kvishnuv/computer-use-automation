"""Deterministic capability execution over the technology-neutral surface."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin
from uuid import uuid4

from pydantic import ValidationError

from computer_use_automation.capabilities.models import (
    ActionType,
    CapabilityArtifact,
    Checkpoint,
    CheckpointCondition,
    InputParameter,
    LocatorCandidate,
    LocatorStrategy,
    OutputParameter,
    ParameterType,
    RetryCondition,
    Step,
    TargetLocator,
)
from computer_use_automation.observability import EvidenceLogger
from computer_use_automation.replay.models import (
    MoneyValue,
    ObservedStateSummary,
    RecoveryRecord,
    ReplayErrorCode,
    ReplayOperationRecord,
    ReplayOperationStatus,
    ReplayRecoverability,
    ReplayResult,
    ReplayStatus,
    ReplayValue,
)
from computer_use_automation.safety.policy import (
    PolicyActionType,
    PolicyDecision,
    PolicyEngine,
    PolicyEvaluationRequest,
)
from computer_use_automation.safety.redactor import Redactor
from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.errors import (
    AmbiguousLocatorError,
    LocatorNotFoundError,
    SurfaceError,
)
from computer_use_automation.surface.models import (
    AttributeLocator,
    ClickRequest,
    CssLocator,
    ExtractTextRequest,
    FillRequest,
    InspectTargetRequest,
    LabelLocator,
    LocatorTarget as SurfaceLocatorTarget,
    NavigateRequest,
    ObserveRequest,
    RelativeLocator,
    RoleNameLocator,
    ScreenshotRequest,
    StartSessionRequest,
    TextLocator,
    WaitRequest,
)

if TYPE_CHECKING:
    from computer_use_automation.handoff.manager import HandoffManager


_PLACEHOLDER = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
_POLICY_ACTIONS = {
    ActionType.NAVIGATE: PolicyActionType.NAVIGATE,
    ActionType.CLICK: PolicyActionType.CLICK,
    ActionType.FILL: PolicyActionType.FILL,
    ActionType.EXTRACT_TEXT: PolicyActionType.EXTRACT_TEXT,
    ActionType.WAIT: PolicyActionType.WAIT,
}


@dataclass(frozen=True)
class _ExecutionFailure:
    error_code: ReplayErrorCode
    safe_message: str
    expected_state: str
    recoverability: ReplayRecoverability


class _PolicyDenied(RuntimeError):
    def __init__(self, *, step_id: str | None, expected_state: str) -> None:
        super().__init__("Policy blocked a deterministic replay operation")
        self.step_id = step_id
        self.expected_state = expected_state


class _OutputValidationError(ValueError):
    pass


class ReplayEngine:
    """Execute only declared artifact behavior; this module has no LLM dependency."""

    def __init__(
        self,
        *,
        surface: SurfaceAdapter,
        policy_engine: PolicyEngine,
        evidence_root: str | Path = "runtime/replay",
        headless: bool = True,
        business_outcome_probe_timeout_ms: int = 250,
        redactor: Redactor | None = None,
        evidence_logger: EvidenceLogger | None = None,
        handoff_manager: HandoffManager | None = None,
    ) -> None:
        self._surface = surface
        self._policy = policy_engine
        self._evidence_root = Path(evidence_root)
        self._headless = headless
        self._outcome_probe_timeout_ms = max(
            100,
            min(business_outcome_probe_timeout_ms, 2_000),
        )
        self._redactor = redactor or Redactor()
        self._evidence_logger = evidence_logger or EvidenceLogger(
            root=self._evidence_root,
            redactor=self._redactor,
        )
        self._handoff_manager = handoff_manager

    async def run(
        self,
        artifact: CapabilityArtifact,
        runtime_inputs: Mapping[str, object],
    ) -> ReplayResult:
        result = await self._run(artifact, runtime_inputs)
        self._evidence_logger.log_replay_result(result)
        return result

    async def _run(
        self,
        artifact: CapabilityArtifact,
        runtime_inputs: Mapping[str, object],
    ) -> ReplayResult:
        run_id = f"replay-{uuid4().hex}"
        started_at = datetime.now(UTC)
        operations: list[ReplayOperationRecord] = []
        recoveries: list[RecoveryRecord] = []
        outputs: dict[str, ReplayValue] = {}
        session_started = False

        capability_id = getattr(
            getattr(artifact, "capability", None),
            "id",
            "unknown_capability",
        )
        capability_version = getattr(
            getattr(artifact, "capability", None),
            "version",
            "0.0.0",
        )
        try:
            validated_artifact = CapabilityArtifact.model_validate_json(
                artifact.model_dump_json()
            )
        except (AttributeError, TypeError, ValueError, ValidationError) as error:
            return self._failure_without_session(
                run_id=run_id,
                capability_id=capability_id,
                capability_version=capability_version,
                started_at=started_at,
                error_code=ReplayErrorCode.ARTIFACT_INVALID,
                expected_state="A valid supported CapabilityArtifact.",
                safe_message=self._safe_error(error),
            )

        capability_id = validated_artifact.capability.id
        capability_version = validated_artifact.capability.version
        try:
            bound_inputs = self._validate_inputs(
                validated_artifact,
                runtime_inputs,
            )
        except (TypeError, ValueError) as error:
            return self._failure_without_session(
                run_id=run_id,
                capability_id=capability_id,
                capability_version=capability_version,
                started_at=started_at,
                error_code=ReplayErrorCode.INPUT_VALIDATION_FAILED,
                expected_state="Runtime inputs satisfy all artifact declarations.",
                safe_message=self._safe_error(error),
            )

        current_step: Step | None = None
        try:
            await self._surface.start_session(
                StartSessionRequest(headless=self._headless)
            )
            session_started = True
            for current_step in validated_artifact.steps:
                failure = await self._execute_step(
                    current_step,
                    validated_artifact,
                    bound_inputs,
                    outputs,
                    operations,
                    recoveries,
                )
                if failure is not None:
                    return await self._failure_with_diagnostics(
                        run_id=run_id,
                        artifact=validated_artifact,
                        started_at=started_at,
                        failure=failure,
                        failed_step=current_step.id,
                        operations=operations,
                        recoveries=recoveries,
                    )

                for outcome in validated_artifact.known_business_outcomes:
                    if current_step.id not in outcome.detect_after_step_ids:
                        continue
                    matched = await self._evaluate_checkpoint(
                        outcome.condition,
                        bound_inputs,
                        outputs,
                        operations,
                        operation_id=f"outcome:{outcome.code}",
                        step_id=current_step.id,
                        timeout_ms=self._outcome_probe_timeout_ms,
                    )
                    if matched:
                        if self._handoff_manager is not None:
                            self._handoff_manager.mark_completed()
                        return ReplayResult(
                            status=ReplayStatus.BUSINESS_OUTCOME,
                            run_id=run_id,
                            capability_id=capability_id,
                            capability_version=capability_version,
                            started_at=started_at,
                            finished_at=datetime.now(UTC),
                            code=outcome.code,
                            details={"description": outcome.description},
                            recoveries=tuple(recoveries),
                            operations=tuple(operations),
                        )

                if self._handoff_manager is not None:
                    handoff = await self._handoff_manager.handle_if_required(
                        run_id=run_id,
                        goal_or_capability=(
                            f"{capability_id} version {capability_version}"
                        ),
                        current_step=current_step.id,
                        capability_id=capability_id,
                        capability_version=capability_version,
                    )
                    if handoff is not None and handoff.resolution.value == "ABORTED":
                        evidence_paths = (
                            (handoff.screenshot_path,)
                            if handoff.screenshot_path is not None
                            else ()
                        )
                        return ReplayResult(
                            status=ReplayStatus.FAILURE,
                            run_id=run_id,
                            capability_id=capability_id,
                            capability_version=capability_version,
                            started_at=started_at,
                            finished_at=datetime.now(UTC),
                            error_code=ReplayErrorCode.HUMAN_ABORTED,
                            failed_step=current_step.id,
                            expected_state=(
                                "The operator resumes the same live browser session."
                            ),
                            recoverability=ReplayRecoverability.NOT_RECOVERABLE,
                            evidence_paths=evidence_paths,
                            recoveries=tuple(recoveries),
                            operations=tuple(operations),
                            safe_message="The operator safely aborted the replay run.",
                        )

                if current_step.expected_post_state is not None:
                    matched = await self._evaluate_checkpoint(
                        current_step.expected_post_state,
                        bound_inputs,
                        outputs,
                        operations,
                        operation_id=f"postcondition:{current_step.id}",
                        step_id=current_step.id,
                        timeout_ms=current_step.execution.timeout_ms,
                    )
                    if not matched:
                        return await self._failure_with_diagnostics(
                            run_id=run_id,
                            artifact=validated_artifact,
                            started_at=started_at,
                            failure=_ExecutionFailure(
                                error_code=ReplayErrorCode.POSTCONDITION_FAILED,
                                safe_message=(
                                    "The declared step postcondition was not satisfied."
                                ),
                                expected_state=(
                                    current_step.expected_post_state.description
                                ),
                                recoverability=ReplayRecoverability.NOT_RECOVERABLE,
                            ),
                            failed_step=current_step.id,
                            operations=operations,
                            recoveries=recoveries,
                        )

            for index, checkpoint in enumerate(
                validated_artifact.checkpoint.all_of,
                start=1,
            ):
                matched = await self._evaluate_checkpoint(
                    checkpoint,
                    bound_inputs,
                    outputs,
                    operations,
                    operation_id=f"final-checkpoint:{index}",
                    step_id=None,
                    timeout_ms=5_000,
                )
                if not matched:
                    return await self._failure_with_diagnostics(
                        run_id=run_id,
                        artifact=validated_artifact,
                        started_at=started_at,
                        failure=_ExecutionFailure(
                            error_code=ReplayErrorCode.CHECKPOINT_FAILED,
                            safe_message=(
                                "The final capability checkpoint was not satisfied."
                            ),
                            expected_state=checkpoint.description,
                            recoverability=ReplayRecoverability.NOT_RECOVERABLE,
                        ),
                        failed_step=None,
                        operations=operations,
                        recoveries=recoveries,
                    )

            if self._handoff_manager is not None:
                self._handoff_manager.mark_completed()
            return ReplayResult(
                status=ReplayStatus.SUCCESS,
                run_id=run_id,
                capability_id=capability_id,
                capability_version=capability_version,
                started_at=started_at,
                finished_at=datetime.now(UTC),
                outputs=outputs,
                recoveries=tuple(recoveries),
                operations=tuple(operations),
            )
        except _PolicyDenied as error:
            return await self._failure_with_diagnostics(
                run_id=run_id,
                artifact=validated_artifact,
                started_at=started_at,
                failure=_ExecutionFailure(
                    error_code=ReplayErrorCode.POLICY_BLOCKED,
                    safe_message="Policy blocked the declared replay operation.",
                    expected_state=error.expected_state,
                    recoverability=ReplayRecoverability.NOT_RECOVERABLE,
                ),
                failed_step=error.step_id,
                operations=operations,
                recoveries=recoveries,
            )
        except Exception as error:
            return await self._failure_with_diagnostics(
                run_id=run_id,
                artifact=validated_artifact,
                started_at=started_at,
                failure=_ExecutionFailure(
                    error_code=ReplayErrorCode.UNEXPECTED_ERROR,
                    safe_message=self._safe_error(error),
                    expected_state=(
                        current_step.purpose
                        if current_step is not None
                        else "Start the declared replay session."
                    ),
                    recoverability=ReplayRecoverability.NOT_RECOVERABLE,
                ),
                failed_step=current_step.id if current_step is not None else None,
                operations=operations,
                recoveries=recoveries,
            )
        finally:
            if session_started:
                try:
                    await self._surface.close()
                except Exception:
                    # Replay is already terminal; closure must not replace its result.
                    pass

    async def _execute_step(
        self,
        step: Step,
        artifact: CapabilityArtifact,
        inputs: dict[str, object],
        outputs: dict[str, ReplayValue],
        operations: list[ReplayOperationRecord],
        recoveries: list[RecoveryRecord],
    ) -> _ExecutionFailure | None:
        pending_recoveries: list[tuple[int, RetryCondition]] = []
        retry = step.execution.retry
        for attempt in range(1, retry.max_attempts + 1):
            current_url = None
            target_url = None
            if step.action is ActionType.NAVIGATE:
                assert step.value_template is not None
                target_url = self._bind(step.value_template, inputs)
            else:
                current_url = (await self._surface.current_url()).url
                if step.action is ActionType.CLICK and step.target is not None:
                    href = self._declared_href(step.target)
                    if href is not None:
                        target_url = urljoin(current_url, href)
                    try:
                        inspection = await self._surface.inspect_target(
                            InspectTargetRequest(
                                target=self._surface_target(step.target),
                                timeout_ms=step.execution.timeout_ms,
                            )
                        )
                        if inspection.navigation_url is not None:
                            target_url = inspection.navigation_url
                    except SurfaceError:
                        # The deterministic click path below reports locator
                        # failures. This read-only inspection exists only to
                        # authorize the resolved destination before clicking.
                        pass

            policy = self._authorize(
                action=_POLICY_ACTIONS[step.action],
                current_url=current_url,
                target_url=target_url,
                operations=operations,
                operation_id=f"step:{step.id}",
                step_id=step.id,
                attempt=attempt,
                expected_state=step.purpose,
            )
            try:
                match = await self._execute_once(
                    step,
                    artifact,
                    inputs,
                    outputs,
                )
            except _OutputValidationError as error:
                operations.append(
                    self._operation_record(
                        operation_id=f"step:{step.id}",
                        step_id=step.id,
                        action=step.action.value,
                        attempt=attempt,
                        policy=policy,
                        status=ReplayOperationStatus.FAILED,
                        safe_description=self._safe_error(error),
                    )
                )
                return _ExecutionFailure(
                    error_code=ReplayErrorCode.OUTPUT_VALIDATION_FAILED,
                    safe_message=self._safe_error(error),
                    expected_state=step.purpose,
                    recoverability=ReplayRecoverability.NOT_RECOVERABLE,
                )
            except SurfaceError as error:
                condition = self._retry_condition(error)
                can_retry = (
                    attempt < retry.max_attempts
                    and condition is not None
                    and condition in retry.retry_on
                )
                operations.append(
                    self._operation_record(
                        operation_id=f"step:{step.id}",
                        step_id=step.id,
                        action=step.action.value,
                        attempt=attempt,
                        policy=policy,
                        status=(
                            ReplayOperationStatus.RECOVERABLE_RUNTIME
                            if can_retry
                            else ReplayOperationStatus.FAILED
                        ),
                        safe_description=self._safe_error(error),
                    )
                )
                if can_retry:
                    assert condition is not None
                    pending_recoveries.append((attempt, condition))
                    if retry.backoff_ms:
                        await self._bounded_backoff(
                            step,
                            attempt,
                            retry.backoff_ms,
                            operations,
                        )
                    continue
                recoveries.extend(
                    RecoveryRecord(
                        step_id=step.id,
                        failed_attempt=failed_attempt,
                        condition=failed_condition.value,
                        recovered=False,
                    )
                    for failed_attempt, failed_condition in pending_recoveries
                )
                error_code = self._surface_error_code(error)
                return _ExecutionFailure(
                    error_code=error_code,
                    safe_message=self._safe_error(error),
                    expected_state=(
                        step.target.description
                        if step.target is not None
                        else step.purpose
                    ),
                    recoverability=(
                        ReplayRecoverability.RETRY_EXHAUSTED
                        if retry.max_attempts > 1
                        else ReplayRecoverability.NOT_RECOVERABLE
                    ),
                )

            candidate_index, used_fallback = match
            operations.append(
                self._operation_record(
                    operation_id=f"step:{step.id}",
                    step_id=step.id,
                    action=step.action.value,
                    attempt=attempt,
                    policy=policy,
                    status=ReplayOperationStatus.SUCCEEDED,
                    safe_description="The declared deterministic step succeeded.",
                    locator_candidate_index=candidate_index,
                    used_fallback=used_fallback,
                )
            )
            recoveries.extend(
                RecoveryRecord(
                    step_id=step.id,
                    failed_attempt=failed_attempt,
                    condition=failed_condition.value,
                    recovered=True,
                )
                for failed_attempt, failed_condition in pending_recoveries
            )
            return None
        raise AssertionError("Retry validation allowed an unreachable replay state")

    async def _execute_once(
        self,
        step: Step,
        artifact: CapabilityArtifact,
        inputs: dict[str, object],
        outputs: dict[str, ReplayValue],
    ) -> tuple[int | None, bool | None]:
        timeout_ms = step.execution.timeout_ms
        if step.action is ActionType.NAVIGATE:
            assert step.value_template is not None
            await self._surface.navigate(
                NavigateRequest(
                    url=self._bind(step.value_template, inputs),
                    wait_until="domcontentloaded",
                    timeout_ms=timeout_ms,
                )
            )
            return None, None

        assert step.target is not None
        target = self._surface_target(step.target)
        if step.action is ActionType.CLICK:
            result = await self._surface.click(
                ClickRequest(target=target, timeout_ms=timeout_ms)
            )
            return result.match.candidate_index, result.match.used_fallback
        if step.action is ActionType.FILL:
            assert step.value_template is not None
            result = await self._surface.fill(
                FillRequest(
                    target=target,
                    value=self._bind(step.value_template, inputs),
                    timeout_ms=timeout_ms,
                )
            )
            return result.match.candidate_index, result.match.used_fallback
        if step.action is ActionType.EXTRACT_TEXT:
            assert step.output is not None
            result = await self._surface.extract_text(
                ExtractTextRequest(target=target, timeout_ms=timeout_ms)
            )
            output = next(
                output for output in artifact.outputs
                if output.name == step.output
            )
            outputs[step.output] = self._parse_output(output, result.text)
            return result.match.candidate_index, result.match.used_fallback
        if step.action is ActionType.WAIT:
            result = await self._surface.wait(
                WaitRequest(
                    target=target,
                    state="visible",
                    timeout_ms=timeout_ms,
                )
            )
            if result.match is None:
                return None, None
            return result.match.candidate_index, result.match.used_fallback
        raise ValueError(f"Unsupported replay action: {step.action}")

    async def _bounded_backoff(
        self,
        step: Step,
        attempt: int,
        duration_ms: int,
        operations: list[ReplayOperationRecord],
    ) -> None:
        current_url = (await self._surface.current_url()).url
        policy = self._authorize(
            action=PolicyActionType.WAIT,
            current_url=current_url,
            target_url=None,
            operations=operations,
            operation_id=f"backoff:{step.id}",
            step_id=step.id,
            attempt=attempt,
            expected_state="Apply the artifact-declared bounded retry backoff.",
        )
        await self._surface.wait(WaitRequest(duration_ms=duration_ms))
        operations.append(
            self._operation_record(
                operation_id=f"backoff:{step.id}",
                step_id=step.id,
                action=PolicyActionType.WAIT.value,
                attempt=attempt,
                policy=policy,
                status=ReplayOperationStatus.SUCCEEDED,
                safe_description="The bounded retry backoff completed.",
            )
        )

    async def _evaluate_checkpoint(
        self,
        checkpoint: Checkpoint,
        inputs: dict[str, object],
        outputs: dict[str, ReplayValue],
        operations: list[ReplayOperationRecord],
        *,
        operation_id: str,
        step_id: str | None,
        timeout_ms: int,
    ) -> bool:
        if checkpoint.condition is CheckpointCondition.OUTPUT_PRESENT:
            assert checkpoint.output_name is not None
            return checkpoint.output_name in outputs

        if checkpoint.condition in {
            CheckpointCondition.URL_EQUALS,
            CheckpointCondition.URL_CONTAINS,
        }:
            assert checkpoint.expected_value_template is not None
            current_url = (await self._surface.current_url()).url
            expected = self._bind(checkpoint.expected_value_template, inputs)
            if checkpoint.condition is CheckpointCondition.URL_EQUALS:
                return current_url == expected
            return expected in current_url

        assert checkpoint.target is not None
        current_url = (await self._surface.current_url()).url
        target = self._surface_target(checkpoint.target)
        action = (
            PolicyActionType.WAIT
            if checkpoint.condition
            in {CheckpointCondition.VISIBLE, CheckpointCondition.HIDDEN}
            else PolicyActionType.EXTRACT_TEXT
        )
        policy = self._authorize(
            action=action,
            current_url=current_url,
            target_url=None,
            operations=operations,
            operation_id=operation_id,
            step_id=step_id,
            attempt=1,
            expected_state=checkpoint.description,
        )
        try:
            if checkpoint.condition in {
                CheckpointCondition.VISIBLE,
                CheckpointCondition.HIDDEN,
            }:
                state = (
                    "visible"
                    if checkpoint.condition is CheckpointCondition.VISIBLE
                    else "hidden"
                )
                result = await self._surface.wait(
                    WaitRequest(
                        target=target,
                        state=state,
                        timeout_ms=timeout_ms,
                    )
                )
                match = result.match
                matched = True
            else:
                result = await self._surface.extract_text(
                    ExtractTextRequest(target=target, timeout_ms=timeout_ms)
                )
                assert checkpoint.expected_value_template is not None
                expected = self._bind(checkpoint.expected_value_template, inputs)
                matched = (
                    result.text == expected
                    if checkpoint.condition is CheckpointCondition.TEXT_EQUALS
                    else expected in result.text
                )
                match = result.match
        except SurfaceError as error:
            operations.append(
                self._operation_record(
                    operation_id=operation_id,
                    step_id=step_id,
                    action=action.value,
                    attempt=1,
                    policy=policy,
                    status=ReplayOperationStatus.NOT_MATCHED,
                    safe_description=self._safe_error(error),
                )
            )
            return False

        operations.append(
            self._operation_record(
                operation_id=operation_id,
                step_id=step_id,
                action=action.value,
                attempt=1,
                policy=policy,
                status=(
                    ReplayOperationStatus.SUCCEEDED
                    if matched
                    else ReplayOperationStatus.NOT_MATCHED
                ),
                safe_description=(
                    "The declared checkpoint matched."
                    if matched
                    else "The declared checkpoint did not match."
                ),
                locator_candidate_index=match.candidate_index,
                used_fallback=match.used_fallback,
            )
        )
        return matched

    def _authorize(
        self,
        *,
        action: PolicyActionType,
        current_url: str | None,
        target_url: str | None,
        operations: list[ReplayOperationRecord],
        operation_id: str,
        step_id: str | None,
        attempt: int,
        expected_state: str,
    ) -> PolicyDecision:
        policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=action,
                current_url=current_url,
                target_url=target_url,
            )
        )
        if not policy.allowed:
            operations.append(
                self._operation_record(
                    operation_id=operation_id,
                    step_id=step_id,
                    action=action.value,
                    attempt=attempt,
                    policy=policy,
                    status=ReplayOperationStatus.BLOCKED,
                    safe_description=policy.safe_description,
                )
            )
            raise _PolicyDenied(
                step_id=step_id,
                expected_state=expected_state,
            )
        return policy

    async def _failure_with_diagnostics(
        self,
        *,
        run_id: str,
        artifact: CapabilityArtifact,
        started_at: datetime,
        failure: _ExecutionFailure,
        failed_step: str | None,
        operations: list[ReplayOperationRecord],
        recoveries: list[RecoveryRecord],
    ) -> ReplayResult:
        observed_state, evidence_paths = await self._capture_diagnostics(
            run_id=run_id,
            failed_step=failed_step,
            operations=operations,
        )
        return ReplayResult(
            status=ReplayStatus.FAILURE,
            run_id=run_id,
            capability_id=artifact.capability.id,
            capability_version=artifact.capability.version,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            error_code=failure.error_code,
            failed_step=failed_step,
            expected_state=failure.expected_state,
            observed_state=observed_state,
            recoverability=failure.recoverability,
            evidence_paths=evidence_paths,
            recoveries=tuple(recoveries),
            operations=tuple(operations),
            safe_message=failure.safe_message,
        )

    async def _capture_diagnostics(
        self,
        *,
        run_id: str,
        failed_step: str | None,
        operations: list[ReplayOperationRecord],
    ) -> tuple[ObservedStateSummary | None, tuple[str, ...]]:
        try:
            current_url = (await self._surface.current_url()).url
        except Exception:
            return None, ()

        observed_state: ObservedStateSummary | None = ObservedStateSummary(
            current_url=current_url
        )
        observe_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.OBSERVE,
                current_url=current_url,
            )
        )
        if observe_policy.allowed:
            try:
                observation = await self._surface.observe(ObserveRequest())
                observed_state = ObservedStateSummary(
                    current_url=observation.current_url,
                    title=self._redactor.redact_text(observation.title),
                    visible_text_excerpt=self._redactor.redact_text(
                        observation.visible_text[:1_000]
                    ),
                    element_count=len(observation.elements),
                )
                status = ReplayOperationStatus.SUCCEEDED
                description = "Captured redacted failure-state context."
            except Exception as error:
                status = ReplayOperationStatus.FAILED
                description = self._safe_error(error)
            operations.append(
                self._operation_record(
                    operation_id="failure:observe",
                    step_id=failed_step,
                    action=PolicyActionType.OBSERVE.value,
                    attempt=1,
                    policy=observe_policy,
                    status=status,
                    safe_description=description,
                )
            )

        screenshot_policy = self._policy.evaluate(
            PolicyEvaluationRequest(
                action_type=PolicyActionType.SCREENSHOT,
                current_url=current_url,
            )
        )
        if not screenshot_policy.allowed:
            return observed_state, ()
        safe_step = re.sub(r"[^a-zA-Z0-9_-]+", "-", failed_step or "final")
        screenshot_path = self._evidence_logger.artifact_path(
            run_id,
            "screenshots",
            f"{safe_step}-failure.png",
        )
        try:
            screenshot = await self._surface.screenshot(
                ScreenshotRequest(path=screenshot_path)
            )
            operations.append(
                self._operation_record(
                    operation_id="failure:screenshot",
                    step_id=failed_step,
                    action=PolicyActionType.SCREENSHOT.value,
                    attempt=1,
                    policy=screenshot_policy,
                    status=ReplayOperationStatus.SUCCEEDED,
                    safe_description="Captured the declared failure screenshot.",
                )
            )
            return observed_state, (screenshot.path,)
        except Exception as error:
            operations.append(
                self._operation_record(
                    operation_id="failure:screenshot",
                    step_id=failed_step,
                    action=PolicyActionType.SCREENSHOT.value,
                    attempt=1,
                    policy=screenshot_policy,
                    status=ReplayOperationStatus.FAILED,
                    safe_description=self._safe_error(error),
                )
            )
            return observed_state, ()

    @staticmethod
    def _failure_without_session(
        *,
        run_id: str,
        capability_id: str,
        capability_version: str,
        started_at: datetime,
        error_code: ReplayErrorCode,
        expected_state: str,
        safe_message: str,
    ) -> ReplayResult:
        return ReplayResult(
            status=ReplayStatus.FAILURE,
            run_id=run_id,
            capability_id=capability_id,
            capability_version=capability_version,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            error_code=error_code,
            expected_state=expected_state,
            recoverability=ReplayRecoverability.NOT_RECOVERABLE,
            safe_message=safe_message,
        )

    @staticmethod
    def _validate_inputs(
        artifact: CapabilityArtifact,
        runtime_inputs: Mapping[str, object],
    ) -> dict[str, object]:
        declared = {parameter.name: parameter for parameter in artifact.inputs}
        extras = set(runtime_inputs) - set(declared)
        if extras:
            raise ValueError(
                f"Undeclared runtime inputs: {', '.join(sorted(extras))}"
            )
        bound: dict[str, object] = {}
        for name, parameter in declared.items():
            if name in runtime_inputs:
                value = runtime_inputs[name]
            elif parameter.required:
                raise ValueError(f"Missing required runtime input: {name}")
            else:
                value = parameter.default
            ReplayEngine._validate_input_value(parameter, value)
            bound[name] = value
        return bound

    @staticmethod
    def _validate_input_value(parameter: InputParameter, value: object) -> None:
        if parameter.type is ParameterType.STRING:
            if not isinstance(value, str):
                raise TypeError(f"Runtime input {parameter.name} must be a string")
            if (
                parameter.constraints.min_length is not None
                and len(value) < parameter.constraints.min_length
            ):
                raise ValueError(f"Runtime input {parameter.name} is too short")
            if (
                parameter.constraints.max_length is not None
                and len(value) > parameter.constraints.max_length
            ):
                raise ValueError(f"Runtime input {parameter.name} is too long")
            if (
                parameter.constraints.pattern is not None
                and re.fullmatch(parameter.constraints.pattern, value) is None
            ):
                raise ValueError(
                    f"Runtime input {parameter.name} does not match its declaration"
                )
            return
        if parameter.type is ParameterType.INTEGER:
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"Runtime input {parameter.name} must be an integer")
            numeric = Decimal(value)
        elif parameter.type is ParameterType.BOOLEAN:
            if not isinstance(value, bool):
                raise TypeError(f"Runtime input {parameter.name} must be a boolean")
            return
        elif parameter.type in {ParameterType.DECIMAL, ParameterType.MONEY}:
            if not isinstance(value, str):
                raise TypeError(
                    f"Runtime input {parameter.name} must be a decimal string"
                )
            try:
                numeric = Decimal(value)
            except InvalidOperation as error:
                raise ValueError(
                    f"Runtime input {parameter.name} is not a decimal"
                ) from error
        else:
            raise TypeError(f"Unsupported runtime input type: {parameter.type}")
        if not numeric.is_finite():
            raise ValueError(f"Runtime input {parameter.name} must be finite")
        if parameter.decimal_places is not None:
            actual_places = max(0, -numeric.as_tuple().exponent)
            if actual_places > parameter.decimal_places:
                raise ValueError(
                    f"Runtime input {parameter.name} exceeds its decimal precision"
                )
        if (
            parameter.constraints.minimum is not None
            and numeric < parameter.constraints.minimum
        ):
            raise ValueError(f"Runtime input {parameter.name} is below its minimum")
        if (
            parameter.constraints.maximum is not None
            and numeric > parameter.constraints.maximum
        ):
            raise ValueError(f"Runtime input {parameter.name} exceeds its maximum")

    @staticmethod
    def _bind(template: str, inputs: dict[str, object]) -> str:
        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in inputs:
                raise ValueError(f"No runtime value was bound for {name}")
            value = inputs[name]
            if isinstance(value, bool):
                return "true" if value else "false"
            return str(value)

        bound = _PLACEHOLDER.sub(replace, template)
        if "{{" in bound or "}}" in bound:
            raise ValueError("Template contains an unresolved placeholder")
        return bound

    @staticmethod
    def _parse_output(parameter: OutputParameter, text: str) -> ReplayValue:
        value = text
        pattern = parameter.normalization.pattern
        if pattern is not None:
            match = re.fullmatch(pattern, text)
            if match is None:
                raise _OutputValidationError(
                    f"Output {parameter.name} did not match its declared format"
                )
            value = match.group("value")
        try:
            if parameter.type is ParameterType.STRING:
                return value
            if parameter.type is ParameterType.INTEGER:
                return int(value)
            if parameter.type is ParameterType.DECIMAL:
                decimal_value = Decimal(value)
                ReplayEngine._validate_output_decimal(parameter, decimal_value)
                return decimal_value
            if parameter.type is ParameterType.BOOLEAN:
                normalized = value.casefold()
                if normalized not in {"true", "false"}:
                    raise ValueError("Boolean output must be true or false")
                return normalized == "true"
            if parameter.type is ParameterType.MONEY:
                assert parameter.currency is not None
                decimal_value = Decimal(value)
                ReplayEngine._validate_output_decimal(parameter, decimal_value)
                return MoneyValue(
                    currency=parameter.currency,
                    amount=decimal_value,
                )
        except (InvalidOperation, ValueError) as error:
            raise _OutputValidationError(
                f"Output {parameter.name} could not be converted to its declared type"
            ) from error
        raise _OutputValidationError(
            f"Unsupported output type for {parameter.name}"
        )

    @staticmethod
    def _validate_output_decimal(
        parameter: OutputParameter,
        value: Decimal,
    ) -> None:
        if not value.is_finite():
            raise ValueError("Numeric outputs must be finite")
        if parameter.decimal_places is not None:
            actual_places = max(0, -value.as_tuple().exponent)
            if actual_places > parameter.decimal_places:
                raise ValueError("Output exceeds its declared decimal precision")

    @staticmethod
    def _surface_target(target: TargetLocator) -> SurfaceLocatorTarget:
        return SurfaceLocatorTarget(
            primary=ReplayEngine._surface_locator(target.primary),
            fallbacks=tuple(
                ReplayEngine._surface_locator(candidate)
                for candidate in target.fallbacks
            ),
        )

    @staticmethod
    def _surface_locator(candidate: LocatorCandidate):
        if candidate.strategy is LocatorStrategy.ROLE_NAME:
            assert candidate.role is not None and candidate.name is not None
            assert candidate.exact is not None
            return RoleNameLocator(
                role=candidate.role,
                name=candidate.name,
                exact=candidate.exact,
            )
        if candidate.strategy is LocatorStrategy.LABEL:
            assert candidate.label is not None and candidate.exact is not None
            return LabelLocator(label=candidate.label, exact=candidate.exact)
        if candidate.strategy is LocatorStrategy.ATTRIBUTE:
            assert candidate.attribute is not None and candidate.value is not None
            assert candidate.tag is not None
            return AttributeLocator(
                attribute=candidate.attribute,
                value=candidate.value,
                tag=candidate.tag,
            )
        if candidate.strategy is LocatorStrategy.TEXT:
            assert candidate.text is not None and candidate.exact is not None
            return TextLocator(text=candidate.text, exact=candidate.exact)
        if candidate.strategy is LocatorStrategy.RELATIVE:
            assert candidate.ancestor_role is not None
            assert candidate.ancestor_name is not None
            assert candidate.target_role is not None
            assert candidate.ancestor_exact is not None
            assert candidate.target_exact is not None
            return RelativeLocator(
                ancestor_role=candidate.ancestor_role,
                ancestor_name=candidate.ancestor_name,
                target_role=candidate.target_role,
                target_name=candidate.target_name,
                ancestor_exact=candidate.ancestor_exact,
                target_exact=candidate.target_exact,
            )
        if candidate.strategy is LocatorStrategy.CSS:
            assert candidate.selector is not None
            return CssLocator(selector=candidate.selector)
        raise TypeError(f"Unsupported artifact locator: {candidate.strategy}")

    @staticmethod
    def _declared_href(target: TargetLocator) -> str | None:
        for candidate in (target.primary, *target.fallbacks):
            if (
                candidate.strategy is LocatorStrategy.ATTRIBUTE
                and candidate.attribute == "href"
            ):
                return candidate.value
        return None

    @staticmethod
    def _retry_condition(error: SurfaceError) -> RetryCondition | None:
        if isinstance(error, LocatorNotFoundError):
            return RetryCondition.LOCATOR_NOT_FOUND
        if "timeout" in str(error).casefold():
            return RetryCondition.TIMEOUT
        if "stale" in str(error).casefold():
            return RetryCondition.STALE_STATE
        return None

    @staticmethod
    def _surface_error_code(error: SurfaceError) -> ReplayErrorCode:
        if isinstance(error, LocatorNotFoundError):
            return ReplayErrorCode.TARGET_NOT_FOUND
        if isinstance(error, AmbiguousLocatorError):
            return ReplayErrorCode.TARGET_AMBIGUOUS
        return ReplayErrorCode.ACTION_FAILED

    @staticmethod
    def _operation_record(
        *,
        operation_id: str,
        step_id: str | None,
        action: str,
        attempt: int,
        policy: PolicyDecision,
        status: ReplayOperationStatus,
        safe_description: str,
        locator_candidate_index: int | None = None,
        used_fallback: bool | None = None,
    ) -> ReplayOperationRecord:
        return ReplayOperationRecord(
            operation_id=operation_id,
            step_id=step_id,
            action=action,
            attempt=attempt,
            policy=policy,
            status=status,
            locator_candidate_index=locator_candidate_index,
            used_fallback=used_fallback,
            safe_description=safe_description[:300],
        )

    def _safe_error(self, error: Exception) -> str:
        message = self._redactor.redact_text(str(error)).strip()
        return f"{type(error).__name__}: {message or 'operation failed'}"[:1_000]
