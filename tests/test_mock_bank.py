from fastapi.testclient import TestClient

from computer_use_automation.mock_bank.app import app


client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "mock-bank"}


def test_member_12345_exists_and_has_savings_balance() -> None:
    search_response = client.get(
        "/members/search",
        params={"member_id": "12345"},
        follow_redirects=True,
    )

    assert search_response.status_code == 200
    assert "Member Details" in search_response.text
    assert "Test Member" in search_response.text
    assert "Checking" in search_response.text
    assert "Savings" in search_response.text

    savings_response = client.get("/members/12345/accounts/savings")

    assert savings_response.status_code == 200
    assert "Savings Account Details" in savings_response.text
    assert "Current balance" in savings_response.text
    assert "USD 12750.42" in savings_response.text


def test_member_99999_is_a_normal_not_found_outcome() -> None:
    response = client.get(
        "/members/search",
        params={"member_id": "99999"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "Member Not Found" in response.text
    assert "No member record matched member ID <strong>99999</strong>" in response.text
    assert "The search completed normally" in response.text


def test_member_77777_shows_manual_verification_state() -> None:
    response = client.get(
        "/members/search",
        params={"member_id": "77777"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert 'role="dialog"' in response.text
    assert "Manual Verification Required" in response.text
    assert "TRAINING-77777" in response.text
    assert "Automated processing cannot continue from this screen" in response.text
    assert "Complete Synthetic Verification" in response.text

    completed = client.post("/members/77777/manual-verification")
    assert completed.status_code == 200
    assert "Member Details" in completed.text
    assert "Synthetic Review Member" in completed.text
    assert "View Savings Account" in completed.text
    assert "Automation may resume" in completed.text
    assert "window.history.replaceState" in completed.text
    assert "/members/77777" in completed.text

    savings = client.get("/members/77777/accounts/savings")
    assert savings.status_code == 200
    assert "Savings Account Details" in savings.text
    assert "USD 450.00" in savings.text
