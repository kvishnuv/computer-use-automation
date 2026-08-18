import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from computer_use_automation.capabilities import (
    ActionType,
    CapabilityArtifact,
    CheckpointCondition,
    DataClassification,
    LocatorStrategy,
    OutputParser,
    ParameterType,
    ProvenanceSource,
)


FIXTURE_PATH = (
    Path(__file__).parents[1]
    / "artifacts"
    / "development"
    / "get_member_savings_balance.json"
)


def fixture_payload() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text())


def validated_fixture() -> CapabilityArtifact:
    return CapabilityArtifact.model_validate_json(FIXTURE_PATH.read_text())


def assert_invalid(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CapabilityArtifact.model_validate_json(json.dumps(payload))


def test_development_fixture_is_a_valid_capability_artifact() -> None:
    artifact = validated_fixture()

    assert artifact.capability.id == "get_member_savings_balance"
    assert artifact.capability.goal_template == (
        "Look up member {{member_id}} and return their current savings balance."
    )
    assert artifact.provenance.source is ProvenanceSource.DEVELOPMENT_FIXTURE
    assert artifact.inputs[0].name == "member_id"
    assert artifact.outputs[0].name == "savings_balance"
    assert artifact.known_business_outcomes[0].code == "MEMBER_NOT_FOUND"


def test_input_declaration_is_typed_constrained_and_runtime_only() -> None:
    artifact = validated_fixture()
    member_id = artifact.inputs[0]
    fill_step = next(step for step in artifact.steps if step.action is ActionType.FILL)

    assert member_id.type is ParameterType.STRING
    assert member_id.required is True
    assert member_id.data_classification is DataClassification.SYNTHETIC
    assert member_id.constraints.min_length == 5
    assert member_id.constraints.max_length == 5
    assert member_id.constraints.pattern == "^[0-9]{5}$"
    assert fill_step.value_template == "{{member_id}}"

    payload = fixture_payload()
    payload["inputs"][0]["constraints"]["minimum"] = 1
    assert_invalid(payload)

    payload = fixture_payload()
    payload["inputs"][0]["required"] = "true"
    assert_invalid(payload)


def test_money_output_has_unambiguous_decimal_normalization() -> None:
    artifact = validated_fixture()
    output = artifact.outputs[0]

    assert output.type is ParameterType.MONEY
    assert output.currency == "USD"
    assert output.decimal_places == 2
    assert output.normalization.parser is OutputParser.MONEY
    assert output.normalization.pattern is not None
    assert "(?P<value>" in output.normalization.pattern
    match = re.fullmatch(output.normalization.pattern, "USD 12750.42")
    assert match is not None
    assert Decimal(match.group("value")) == Decimal("12750.42")

    payload = fixture_payload()
    payload["outputs"][0]["normalization"]["parser"] = "STRING"
    assert_invalid(payload)

    payload = fixture_payload()
    payload["outputs"][0]["normalization"]["pattern"] = "USD [0-9.]+"
    assert_invalid(payload)


def test_invalid_action_type_is_rejected() -> None:
    payload = fixture_payload()
    payload["steps"][0]["action"] = "TYPE_WITHOUT_SCHEMA_SUPPORT"
    assert_invalid(payload)


def test_locator_requires_complete_explicit_semantics() -> None:
    payload = fixture_payload()
    payload["steps"][1]["target"]["primary"] = {
        "strategy": "ROLE_NAME",
        "role": "link",
        "name": "Open Member Search",
    }
    assert_invalid(payload)


def test_locator_priority_and_css_final_fallback_are_enforced() -> None:
    artifact = validated_fixture()
    extraction_target = artifact.steps[-1].target

    assert extraction_target is not None
    assert extraction_target.primary.strategy is LocatorStrategy.RELATIVE
    assert extraction_target.fallbacks[-1].strategy is LocatorStrategy.CSS

    payload = fixture_payload()
    payload["steps"][-1]["target"]["primary"] = {
        "strategy": "CSS",
        "selector": ".balance-row td",
    }
    payload["steps"][-1]["target"]["fallbacks"] = []
    assert_invalid(payload)


@pytest.mark.parametrize("locator_name", ["Password", "Authorization token"])
def test_sensitive_or_parameterized_locators_are_rejected(locator_name: str) -> None:
    payload = fixture_payload()
    payload["steps"][1]["target"]["primary"]["name"] = locator_name
    assert_invalid(payload)

    payload = fixture_payload()
    payload["steps"][1]["target"]["primary"]["name"] = "Member {{member_id}}"
    assert_invalid(payload)


def test_parameterization_requires_declared_canonical_placeholders() -> None:
    payload = fixture_payload()
    payload["steps"][2]["value_template"] = "{{unknown_input}}"
    assert_invalid(payload)

    payload = fixture_payload()
    payload["steps"][2]["value_template"] = "{{ member_id }}"
    assert_invalid(payload)


def test_required_input_must_be_bound_in_goal_and_executable_step() -> None:
    payload = fixture_payload()
    payload["steps"][2]["value_template"] = "synthetic-fixed-value"
    assert_invalid(payload)

    payload = fixture_payload()
    payload["capability"]["goal_template"] = (
        "Look up a synthetic member and return their current savings balance."
    )
    assert_invalid(payload)


def test_optional_input_requires_a_safe_typed_default() -> None:
    payload = fixture_payload()
    payload["inputs"][0]["required"] = False
    assert_invalid(payload)

    payload["inputs"][0]["default"] = "00000"
    artifact = CapabilityArtifact.model_validate_json(json.dumps(payload))
    assert artifact.inputs[0].default == "00000"

    payload["inputs"][0]["data_classification"] = "SENSITIVE_RUNTIME"
    assert_invalid(payload)


def test_final_success_requires_typed_outputs_and_surface_state() -> None:
    artifact = validated_fixture()

    assert {condition.condition for condition in artifact.checkpoint.all_of} == {
        CheckpointCondition.URL_EQUALS,
        CheckpointCondition.OUTPUT_PRESENT,
    }

    payload = fixture_payload()
    payload["checkpoint"]["all_of"] = [payload["checkpoint"]["all_of"][1]]
    assert_invalid(payload)

    payload = fixture_payload()
    payload["checkpoint"]["all_of"][1]["output_name"] = "undeclared_output"
    assert_invalid(payload)


def test_business_outcome_is_terminal_and_bound_to_a_known_step() -> None:
    artifact = validated_fixture()
    outcome = artifact.known_business_outcomes[0]

    assert outcome.status == "BUSINESS_OUTCOME"
    assert outcome.terminal is True
    assert outcome.detect_after_step_ids == ("submit_search",)

    payload = fixture_payload()
    payload["known_business_outcomes"][0]["detect_after_step_ids"] = [
        "unknown_step"
    ]
    assert_invalid(payload)


def test_policy_scope_is_complete_for_deterministic_replay() -> None:
    artifact = validated_fixture()

    assert set(step.action for step in artifact.steps) <= set(
        artifact.policy.allowed_actions
    )
    assert artifact.policy.allowed_origins == ("http://127.0.0.1:8000",)

    payload = fixture_payload()
    payload["policy"]["allowed_actions"].remove("CLICK")
    assert_invalid(payload)

    payload = fixture_payload()
    payload["steps"][0]["value_template"] = "http://example.test/"
    assert_invalid(payload)


def test_vendor_identity_and_tenant_override_seam_are_constrained() -> None:
    artifact = validated_fixture()
    override = artifact.compatibility.tenant_override

    assert artifact.target.application == artifact.compatibility.application
    assert artifact.target.vendor == artifact.compatibility.vendor
    assert override is not None
    assert override.allowed_fields == ("steps.target",)

    payload = fixture_payload()
    payload["compatibility"]["tenant_override"]["allowed_step_ids"].append(
        "unknown_step"
    )
    assert_invalid(payload)

    payload = fixture_payload()
    payload["compatibility"]["tenant_override"]["allowed_fields"] = [
        "steps.action"
    ]
    assert_invalid(payload)


@pytest.mark.parametrize(
    "unsafe_value",
    [
        "Unsafe embedded value " + "sk-" + "abcdefghijklmnopqrstuvwxyz123456",
        "Unsafe embedded value " + "ghp_" + "abcdefghijklmnopqrstuvwxyz123456",
        "Contact person@example.test for the real record",
        "Real identifier 123-45-6789 must not be persisted",
    ],
)
def test_sensitive_values_are_rejected(unsafe_value: str) -> None:
    payload = fixture_payload()
    payload["capability"]["description"] = unsafe_value
    assert_invalid(payload)


def test_unknown_transcript_runtime_state_and_credential_urls_are_rejected() -> None:
    for prohibited_field in (
        "raw_model_transcript",
        "hidden_chain_of_thought",
        "cookies",
        "runtime_input_values",
    ):
        payload = fixture_payload()
        payload[prohibited_field] = "not permitted"
        assert_invalid(payload)

    payload = fixture_payload()
    payload["steps"][0]["value_template"] = (
        "http://operator:secret@127.0.0.1:8000/"
    )
    assert_invalid(payload)

    payload = fixture_payload()
    payload["steps"][0]["value_template"] = (
        "http://127.0.0.1:8000/?token=not-permitted"
    )
    assert_invalid(payload)


def test_json_serialization_round_trip() -> None:
    artifact = validated_fixture()

    serialized = artifact.model_dump_json(indent=2)
    restored = CapabilityArtifact.model_validate_json(serialized)

    assert restored == artifact


def test_schema_version_is_explicit_and_enforced() -> None:
    artifact = validated_fixture()
    assert artifact.schema_version == "1.0"

    payload = fixture_payload()
    payload["schema_version"] = "2.0"
    assert_invalid(payload)
