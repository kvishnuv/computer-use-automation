"""Deterministic synthetic data for the local mock bank."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Account(BaseModel):
    """A synthetic account displayed by the mock bank."""

    model_config = ConfigDict(frozen=True)

    account_type: Literal["Checking", "Savings"]
    account_reference: str
    current_balance: Decimal
    currency: Literal["USD"] = "USD"


class Member(BaseModel):
    """A synthetic member record displayed by the mock bank."""

    model_config = ConfigDict(frozen=True)

    member_id: str
    name: str
    accounts: tuple[Account, ...]
    requires_manual_verification: bool = False


MEMBERS: dict[str, Member] = {
    "12345": Member(
        member_id="12345",
        name="Test Member",
        accounts=(
            Account(
                account_type="Checking",
                account_reference="CHK-0042",
                current_balance=Decimal("1842.17"),
            ),
            Account(
                account_type="Savings",
                account_reference="SAV-0088",
                current_balance=Decimal("12750.42"),
            ),
        ),
    ),
    "77777": Member(
        member_id="77777",
        name="Synthetic Review Member",
        accounts=(
            Account(
                account_type="Checking",
                account_reference="CHK-0077",
                current_balance=Decimal("90.00"),
            ),
            Account(
                account_type="Savings",
                account_reference="SAV-0077",
                current_balance=Decimal("450.00"),
            ),
        ),
        requires_manual_verification=True,
    ),
}


def get_member(member_id: str) -> Member | None:
    """Return a synthetic member by its exact identifier."""

    return MEMBERS.get(member_id)


def get_account(member: Member, account_type: str) -> Account | None:
    """Return a member account using a case-insensitive account type."""

    normalized_type = account_type.casefold()
    return next(
        (
            account
            for account in member.accounts
            if account.account_type.casefold() == normalized_type
        ),
        None,
    )
