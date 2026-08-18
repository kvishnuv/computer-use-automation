import pytest
from pydantic import ValidationError

from computer_use_automation.surface.models import (
    LOCATOR_PRIORITY,
    AttributeLocator,
    CssLocator,
    LabelLocator,
    LocatorStrategy,
    LocatorTarget,
    RelativeLocator,
    RoleNameLocator,
    TextLocator,
    WaitRequest,
)


def test_locator_priority_matches_project_rules() -> None:
    assert LOCATOR_PRIORITY == {
        LocatorStrategy.ROLE_NAME: 1,
        LocatorStrategy.LABEL: 2,
        LocatorStrategy.ATTRIBUTE: 3,
        LocatorStrategy.TEXT: 4,
        LocatorStrategy.RELATIVE: 5,
        LocatorStrategy.CSS: 6,
    }


def test_locator_target_preserves_declared_fallback_order() -> None:
    target = LocatorTarget(
        primary=RoleNameLocator(role="button", name="Search"),
        fallbacks=(
            LabelLocator(label="Search"),
            AttributeLocator(tag="button", attribute="type", value="submit"),
            TextLocator(text="Search"),
            RelativeLocator(
                ancestor_role="form",
                ancestor_name="Member Search",
                target_role="button",
                target_name="Search",
            ),
            CssLocator(selector="form button[type='submit']"),
        ),
    )

    assert [candidate.strategy for candidate in target.candidates] == [
        LocatorStrategy.ROLE_NAME,
        LocatorStrategy.LABEL,
        LocatorStrategy.ATTRIBUTE,
        LocatorStrategy.TEXT,
        LocatorStrategy.RELATIVE,
        LocatorStrategy.CSS,
    ]


def test_wait_request_requires_exactly_one_mode() -> None:
    with pytest.raises(ValidationError):
        WaitRequest()

    with pytest.raises(ValidationError):
        WaitRequest(duration_ms=1, target=LocatorTarget(primary=TextLocator(text="x")))


def test_attribute_locator_rejects_arbitrary_attribute_names() -> None:
    with pytest.raises(ValidationError):
        AttributeLocator(attribute="onclick", value="unsafe()")
