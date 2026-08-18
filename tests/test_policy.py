from computer_use_automation.capabilities import ActionType as ArtifactActionType
from computer_use_automation.safety import (
    PolicyActionType,
    PolicyConfig,
    PolicyDecision,
    PolicyEngine,
    PolicyEvaluationRequest,
    PolicyReasonCode,
    RiskClassification,
)


LOCAL_BANK = "http://127.0.0.1:8000"


def evaluate(
    engine: PolicyEngine,
    action_type: PolicyActionType,
    *,
    current_url: str | None = None,
    target_url: str | None = None,
) -> PolicyDecision:
    return engine.evaluate(
        PolicyEvaluationRequest(
            action_type=action_type,
            current_url=current_url,
            target_url=target_url,
        )
    )


def test_artifact_actions_map_to_the_shared_policy_vocabulary() -> None:
    policy_actions = {action.value for action in PolicyActionType}

    assert {action.value for action in ArtifactActionType} <= policy_actions


def test_allowed_local_navigation_is_safe() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.NAVIGATE,
        target_url=f"{LOCAL_BANK}/members/search",
    )

    assert decision.allowed is True
    assert decision.classification is RiskClassification.SAFE
    assert decision.reason_code is PolicyReasonCode.SAFE_APPROVED


def test_external_navigation_is_blocked() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.NAVIGATE,
        target_url="https://example.test/members/search",
    )

    assert decision.allowed is False
    assert decision.classification is RiskClassification.BLOCKED
    assert decision.reason_code is PolicyReasonCode.ORIGIN_NOT_ALLOWED
    assert "example.test" not in decision.safe_description


def test_click_with_external_destination_is_blocked_before_navigation() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.CLICK,
        current_url=f"{LOCAL_BANK}/members/12345",
        target_url="https://example.test/",
    )

    assert decision.allowed is False
    assert decision.classification is RiskClassification.BLOCKED
    assert decision.reason_code is PolicyReasonCode.ORIGIN_NOT_ALLOWED


def test_ordinary_fake_bank_action_is_safe() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.FILL,
        current_url=f"{LOCAL_BANK}/members/search",
    )

    assert decision.allowed is True
    assert decision.classification is RiskClassification.SAFE
    assert "synthetic" in decision.safe_description.casefold()


def test_value_free_human_instrumentation_is_safe_on_local_app() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.HUMAN_INSTRUMENTATION,
        current_url=f"{LOCAL_BANK}/members/77777",
    )

    assert decision.allowed is True
    assert decision.classification is RiskClassification.SAFE


def test_simulated_irreversible_action_requires_human() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.SIMULATED_IRREVERSIBLE,
        current_url=f"{LOCAL_BANK}/members/77777",
    )

    assert decision.allowed is False
    assert decision.classification is RiskClassification.REQUIRES_HUMAN
    assert decision.reason_code is PolicyReasonCode.HUMAN_APPROVAL_REQUIRED


def test_destructive_action_is_blocked() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.DELETE,
        current_url=f"{LOCAL_BANK}/members/12345",
    )

    assert decision.allowed is False
    assert decision.classification is RiskClassification.BLOCKED
    assert decision.reason_code is PolicyReasonCode.ACTION_BLOCKED


def test_unknown_local_route_and_sensitive_query_are_blocked() -> None:
    engine = PolicyEngine.default()

    unknown_route = evaluate(
        engine,
        PolicyActionType.NAVIGATE,
        target_url=f"{LOCAL_BANK}/admin",
    )
    assert unknown_route.reason_code is PolicyReasonCode.ROUTE_NOT_ALLOWED

    sensitive_query = evaluate(
        engine,
        PolicyActionType.NAVIGATE,
        target_url=f"{LOCAL_BANK}/members/search?token=synthetic-placeholder",
    )
    assert sensitive_query.reason_code is PolicyReasonCode.SENSITIVE_URL_BLOCKED


def test_malformed_network_port_returns_a_typed_blocked_decision() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.NAVIGATE,
        target_url="http://127.0.0.1:99999/",
    )

    assert decision.allowed is False
    assert decision.classification is RiskClassification.BLOCKED
    assert decision.reason_code is PolicyReasonCode.INVALID_TARGET_URL


def test_fake_member_search_query_remains_allowed() -> None:
    decision = evaluate(
        PolicyEngine.default(),
        PolicyActionType.NAVIGATE,
        target_url=f"{LOCAL_BANK}/members/search?member_id=12345",
    )

    assert decision.allowed is True


def test_domain_only_policy_configuration_is_supported() -> None:
    payload = PolicyEngine.default().config.model_dump(mode="json")
    payload["allowed_origins"] = []
    payload["allowed_domains"] = ["localhost"]
    engine = PolicyEngine(PolicyConfig.model_validate(payload))

    decision = evaluate(
        engine,
        PolicyActionType.NAVIGATE,
        target_url="http://localhost:9123/members/search",
    )

    assert decision.allowed is True
