import json

from computer_use_automation.safety import REDACTED, Redactor


def test_openai_api_key_is_redacted_without_hiding_fake_member_id() -> None:
    synthetic_key = "sk-" + "synthetic-placeholder-0123456789"
    source = {"OPENAI_API_KEY": synthetic_key, "member_id": "12345"}

    redacted = Redactor().redact(source)

    assert redacted == {"OPENAI_API_KEY": REDACTED, "member_id": "12345"}
    assert synthetic_key not in json.dumps(redacted)
    assert source["OPENAI_API_KEY"] == synthetic_key

    message = Redactor().redact_text(f"configured key={synthetic_key}")
    assert synthetic_key not in message


def test_provider_masked_api_key_error_is_fully_redacted() -> None:
    message = (
        "Incorrect API key provided: EXAMPLE_AB***_VALUE. "
        "Review local configuration."
    )

    redacted = Redactor().redact_text(message)

    assert "EXAMPLE" not in redacted
    assert "***" not in redacted
    assert REDACTED in redacted


def test_authorization_header_is_redacted_case_insensitively() -> None:
    synthetic_authorization = "Bearer " + "synthetic-authorization-value"
    redacted = Redactor().redact(
        {"headers": {"aUtHoRiZaTiOn": synthetic_authorization}}
    )

    assert redacted["headers"]["aUtHoRiZaTiOn"] == REDACTED
    assert synthetic_authorization not in json.dumps(redacted)


def test_password_and_secret_looking_nested_fields_are_redacted() -> None:
    redacted = Redactor().redact(
        {
            "form": {"password": "synthetic-password-value"},
            "refresh_token": "synthetic-token-value",
            "member_id": "99999",
        }
    )

    assert redacted["form"]["password"] == REDACTED
    assert redacted["refresh_token"] == REDACTED
    assert redacted["member_id"] == "99999"


def test_ssn_looking_value_is_redacted_inside_text() -> None:
    ssn_like_value = "123" + "-45-" + "6789"
    redacted = Redactor().redact_text(
        f"Synthetic log accidentally included {ssn_like_value}; remove it."
    )

    assert ssn_like_value not in redacted
    assert REDACTED in redacted


def test_cookies_and_sensitive_account_values_are_redacted() -> None:
    redacted = Redactor().redact(
        {
            "Cookie": "session=synthetic-cookie-value",
            "account_reference": "S-10001",
            "savings_balance": "USD 12750.42",
            "account_type": "Savings",
        }
    )

    assert redacted["Cookie"] == REDACTED
    assert redacted["account_reference"] == REDACTED
    assert redacted["savings_balance"] == REDACTED
    assert redacted["account_type"] == "Savings"

    summary = Redactor().redact_text("Observed synthetic balance USD 12750.42.")
    assert "12750.42" not in summary
    assert REDACTED in summary


def test_local_account_names_are_redacted_from_evidence_paths() -> None:
    redactor = Redactor()

    unix_path = redactor.redact_text(
        "/Users/local-person/project/evidence/run/events.jsonl"
    )
    windows_path = redactor.redact_text(
        r"C:\Users\local-person\project\evidence\events.jsonl"
    )

    assert unix_path == "[REDACTED]/project/evidence/run/events.jsonl"
    assert windows_path == r"[REDACTED]\project\evidence\events.jsonl"
