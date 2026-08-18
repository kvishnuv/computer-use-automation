from datetime import UTC, datetime

import pytest

from computer_use_automation.capabilities import (
    ActionType,
    ArtifactRecorder,
    CapabilityCompilationError,
    CapabilityCompiler,
    CheckpointCondition,
    LocatorStrategy,
    ParameterType,
    ProvenanceSource,
)
from computer_use_automation.discovery import (
    DiscoveryAction,
    DiscoveryActionRecord,
    DiscoveryDecision,
    DiscoveryElement,
    DiscoveryEvent,
    DiscoveryEventAction,
    DiscoveryEventType,
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryState,
    ObservationSummary,
)
from computer_use_automation.safety import (
    PolicyDecision,
    PolicyReasonCode,
    RiskClassification,
)


RUN_ID = "disc-" + "a" * 32
GOAL = "Look up member {{member_id}} and return their current savings balance."
LOCAL_BANK = "http://127.0.0.1:8000"
CREATED_AT = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)


def _safe_policy() -> PolicyDecision:
    return PolicyDecision(
        allowed=True,
        classification=RiskClassification.SAFE,
        reason_code=PolicyReasonCode.SAFE_APPROVED,
        safe_description="The synthetic local browser action is approved.",
    )


def _element(
    reference: str,
    *,
    tag: str,
    role: str,
    name: str,
    label: str | None = None,
    text: str | None = None,
    attributes: dict[str, str] | None = None,
    interactive: bool = True,
) -> DiscoveryElement:
    return DiscoveryElement(
        reference=reference,
        tag=tag,
        interactive=interactive,
        role=role,
        accessible_name=name,
        label=label,
        text=text,
        stable_attributes=attributes or {},
    )


def _decision(
    action: DiscoveryAction,
    reference: str,
    *,
    value: str | None = None,
    output_name: str | None = None,
    summary: str = "Use the selected semantic control.",
) -> DiscoveryDecision:
    return DiscoveryDecision(
        action=action,
        temporary_element_ref=reference,
        value=value,
        output_name=output_name,
        decision_summary=summary,
    )


def _successful_run(
    *,
    first_summary: str = "Open the visible member search link.",
) -> tuple[DiscoveryRequest, DiscoveryResult]:
    request = DiscoveryRequest(
        goal_template=GOAL,
        target_url=LOCAL_BANK,
        runtime_parameters={"member_id": "12345"},
        max_steps=10,
        timeout_seconds=30,
    )
    records = (
        DiscoveryActionRecord(
            step=1,
            decision=_decision(
                DiscoveryAction.CLICK,
                "e1",
                summary=first_summary,
            ),
            source_url=f"{LOCAL_BANK}/",
            result_url=f"{LOCAL_BANK}/members/search",
            observed_element=_element(
                "e1",
                tag="a",
                role="link",
                name="Open Member Search",
                text="Open Member Search",
                attributes={"href": "/members/search"},
            ),
            timeout_ms=5_000,
        ),
        DiscoveryActionRecord(
            step=2,
            decision=_decision(
                DiscoveryAction.FILL,
                "e2",
                value="12345",
            ),
            source_url=f"{LOCAL_BANK}/members/search",
            result_url=f"{LOCAL_BANK}/members/search",
            observed_element=_element(
                "e2",
                tag="input",
                role="textbox",
                name="Member ID",
                label="Member ID",
                attributes={
                    "id": "member-id",
                    "name": "member_id",
                    "inputmode": "numeric",
                },
            ),
            timeout_ms=5_000,
        ),
        DiscoveryActionRecord(
            step=3,
            decision=_decision(DiscoveryAction.CLICK, "e3"),
            source_url=f"{LOCAL_BANK}/members/search",
            result_url=f"{LOCAL_BANK}/members/12345",
            observed_element=_element(
                "e3",
                tag="button",
                role="button",
                name="Search",
                text="Search",
                attributes={"type": "submit"},
            ),
            timeout_ms=5_000,
        ),
        DiscoveryActionRecord(
            step=4,
            decision=_decision(DiscoveryAction.CLICK, "e4"),
            source_url=f"{LOCAL_BANK}/members/12345",
            result_url=f"{LOCAL_BANK}/members/12345/accounts/savings",
            observed_element=_element(
                "e4",
                tag="a",
                role="link",
                name="View Savings Account",
                text="View Savings Account",
                attributes={
                    "href": "/members/12345/accounts/savings",
                },
            ),
            timeout_ms=5_000,
        ),
        DiscoveryActionRecord(
            step=5,
            decision=_decision(
                DiscoveryAction.EXTRACT,
                "e5",
                output_name="savings_balance",
            ),
            source_url=f"{LOCAL_BANK}/members/12345/accounts/savings",
            result_url=f"{LOCAL_BANK}/members/12345/accounts/savings",
            observed_element=_element(
                "e5",
                tag="td",
                role="cell",
                name="USD 12750.42",
                text="USD 12750.42",
                interactive=False,
            ),
            timeout_ms=5_000,
        ),
    )
    event_actions = (
        DiscoveryEventAction.CLICK,
        DiscoveryEventAction.FILL,
        DiscoveryEventAction.CLICK,
        DiscoveryEventAction.CLICK,
        DiscoveryEventAction.EXTRACT,
    )
    events = [
        DiscoveryEvent(
            run_id=RUN_ID,
            step=0,
            timestamp=CREATED_AT,
            event_type=DiscoveryEventType.ACTION,
            decision_summary="Open the approved target application.",
            proposed_action=DiscoveryEventAction.NAVIGATE,
            policy_result=_safe_policy(),
            action_result={"status": "succeeded"},
        )
    ]
    events.extend(
        DiscoveryEvent(
            run_id=RUN_ID,
            step=record.step,
            timestamp=CREATED_AT,
            event_type=DiscoveryEventType.ACTION,
            decision_summary="Execute one approved discovery action.",
            proposed_action=event_action,
            policy_result=_safe_policy(),
            action_result={"status": "succeeded"},
        )
        for record, event_action in zip(records, event_actions, strict=True)
    )
    events.append(
        DiscoveryEvent(
            run_id=RUN_ID,
            step=6,
            timestamp=CREATED_AT,
            event_type=DiscoveryEventType.TERMINAL,
            observation_summary=ObservationSummary(
                current_url=f"{LOCAL_BANK}/members/12345/accounts/savings",
                title="Savings Account Details",
                visible_text_characters=200,
                element_count=4,
                interactive_element_count=1,
            ),
            decision_summary="The requested savings balance has been collected.",
            proposed_action=DiscoveryEventAction.COMPLETE,
            action_result={"output_names": ["savings_balance"]},
        )
    )
    result = DiscoveryResult(
        run_id=RUN_ID,
        state=DiscoveryState.COMPLETE,
        steps_completed=6,
        outputs={"savings_balance": "USD 12750.42"},
        events=tuple(events),
        action_records=records,
        session_id="synthetic-session",
    )
    return request, result


def _compiled():
    request, result = _successful_run()
    return CapabilityCompiler().compile(
        request,
        result,
        created_at=CREATED_AT,
    )


def test_compiler_parameterizes_runtime_values() -> None:
    artifact = _compiled()
    fill_step = next(step for step in artifact.steps if step.action is ActionType.FILL)
    savings_step = next(
        step
        for step in artifact.steps
        if step.expected_post_state is not None
        and "accounts/savings"
        in (step.expected_post_state.expected_value_template or "")
    )

    assert fill_step.value_template == "{{member_id}}"
    assert savings_step.expected_post_state is not None
    assert savings_step.expected_post_state.expected_value_template == (
        f"{LOCAL_BANK}/members/{{{{member_id}}}}/accounts/savings"
    )
    assert "/members/{{member_id}}" in artifact.policy.allowed_route_templates
    assert (
        "/members/{{member_id}}/accounts/savings"
        in artifact.policy.allowed_route_templates
    )
    assert "12345" not in artifact.model_dump_json()


def test_compiler_retains_explicit_bounded_execution_behavior() -> None:
    artifact = _compiled()

    assert all(step.execution.timeout_ms > 0 for step in artifact.steps)
    assert all(step.execution.retry.max_attempts == 1 for step in artifact.steps)
    assert artifact.steps[0].execution.timeout_ms == 10_000
    assert all(step.execution.timeout_ms == 5_000 for step in artifact.steps[1:])


def test_compiler_converts_temporary_references_to_semantic_locators() -> None:
    artifact = _compiled()
    serialized = artifact.model_dump_json()
    action_steps = artifact.steps[1:]
    open_search = action_steps[0]
    open_savings = next(
        step for step in action_steps if "Savings Account" in step.target.description
    )
    extraction = next(
        step for step in action_steps if step.action is ActionType.EXTRACT_TEXT
    )

    assert open_search.target is not None
    assert open_search.target.primary.strategy is LocatorStrategy.ROLE_NAME
    assert open_savings.target is not None
    assert all(
        "12345" not in candidate.model_dump_json()
        for candidate in (
            open_savings.target.primary,
            *open_savings.target.fallbacks,
        )
    )
    assert extraction.target is not None
    assert extraction.target.primary.strategy is LocatorStrategy.RELATIVE
    assert "ELEMENT_REFERENCE" not in serialized
    assert '"e1"' not in serialized


def test_compiler_declares_typed_input_and_output() -> None:
    artifact = _compiled()
    member_id = artifact.inputs[0]
    balance = artifact.outputs[0]

    assert member_id.name == "member_id"
    assert member_id.type is ParameterType.STRING
    assert member_id.required is True
    assert member_id.constraints.pattern == "^[0-9]{5}$"
    assert balance.name == "savings_balance"
    assert balance.type is ParameterType.MONEY
    assert balance.currency == "USD"
    assert balance.decimal_places == 2


def test_compiler_requires_explicit_ui_success_checkpoint() -> None:
    artifact = _compiled()
    visible = next(
        checkpoint
        for checkpoint in artifact.checkpoint.all_of
        if checkpoint.condition is CheckpointCondition.VISIBLE
    )
    output = next(
        checkpoint
        for checkpoint in artifact.checkpoint.all_of
        if checkpoint.condition is CheckpointCondition.OUTPUT_PRESENT
    )

    assert visible.target is not None
    assert visible.target.primary.name == "Savings Account Details"
    assert output.output_name == "savings_balance"


def test_compiler_declares_member_not_found_business_outcome() -> None:
    artifact = _compiled()
    outcome = artifact.known_business_outcomes[0]

    assert outcome.code == "MEMBER_NOT_FOUND"
    assert outcome.status == "BUSINESS_OUTCOME"
    assert outcome.condition.condition is CheckpointCondition.VISIBLE
    assert outcome.detect_after_step_ids[0] in {step.id for step in artifact.steps}


def test_compiler_sets_safe_llm_discovery_provenance() -> None:
    artifact = _compiled()

    assert artifact.schema_version == "1.0"
    assert artifact.provenance.source is ProvenanceSource.LLM_DISCOVERY
    assert artifact.provenance.discovery_run_id == RUN_ID
    assert artifact.provenance.created_at == CREATED_AT


def test_artifact_recorder_serializes_reloads_and_validates(tmp_path) -> None:
    artifact = _compiled()
    destination = tmp_path / "get_member_savings_balance.json"

    reloaded = ArtifactRecorder().record(artifact, destination)

    assert reloaded == artifact
    assert destination.exists()
    assert destination.read_text().endswith("\n")


def test_compiler_excludes_model_transcript_secrets_and_screenshots() -> None:
    secret = "sk-" + "A" * 32
    marker = f"RAW_MODEL_TRANSCRIPT {secret} hidden chain-of-thought"
    request, result = _successful_run(first_summary=marker)

    artifact = CapabilityCompiler().compile(
        request,
        result,
        created_at=CREATED_AT,
    )
    serialized = artifact.model_dump_json()

    assert "RAW_MODEL_TRANSCRIPT" not in serialized
    assert secret not in serialized
    assert "chain-of-thought" not in serialized
    assert "screenshot" not in serialized.casefold()
    assert "temporary_element_ref" not in serialized


def test_compiler_rejects_non_successful_or_unsafe_runs() -> None:
    request, result = _successful_run()
    failed = result.model_copy(
        update={"state": DiscoveryState.FAILURE, "safe_error": "synthetic failure"}
    )
    with pytest.raises(CapabilityCompilationError):
        CapabilityCompiler().compile(request, failed)

    unsafe_events = list(result.events)
    unsafe_events[1] = unsafe_events[1].model_copy(update={"policy_result": None})
    unsafe = result.model_copy(update={"events": tuple(unsafe_events)})
    with pytest.raises(CapabilityCompilationError):
        CapabilityCompiler().compile(request, unsafe)


def test_compiler_rejects_balance_extracted_from_wrong_account_page() -> None:
    request, result = _successful_run()
    records = list(result.action_records)
    records[-1] = records[-1].model_copy(
        update={
            "source_url": f"{LOCAL_BANK}/members/12345/accounts/checking",
            "result_url": f"{LOCAL_BANK}/members/12345/accounts/checking",
        }
    )

    with pytest.raises(
        CapabilityCompilationError,
        match="expected Savings Account Details route",
    ):
        CapabilityCompiler().compile(
            request,
            result.model_copy(update={"action_records": tuple(records)}),
        )


def test_compiler_requires_complete_decision_on_savings_page() -> None:
    request, result = _successful_run()
    events = list(result.events)
    terminal = events[-1]
    assert terminal.observation_summary is not None
    events[-1] = terminal.model_copy(
        update={
            "observation_summary": terminal.observation_summary.model_copy(
                update={
                    "current_url": (
                        f"{LOCAL_BANK}/members/12345/accounts/checking"
                    )
                }
            )
        }
    )

    with pytest.raises(
        CapabilityCompilationError,
        match="COMPLETE decision",
    ):
        CapabilityCompiler().compile(
            request,
            result.model_copy(update={"events": tuple(events)}),
        )
