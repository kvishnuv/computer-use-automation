"""Typed, implementation-neutral models for UI surface operations."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class SurfaceModel(BaseModel):
    """Strict immutable base for data crossing the surface boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class LocatorStrategy(StrEnum):
    """Supported locator strategies in preferred robustness order."""

    ROLE_NAME = "ROLE_NAME"
    LABEL = "LABEL"
    ATTRIBUTE = "ATTRIBUTE"
    TEXT = "TEXT"
    RELATIVE = "RELATIVE"
    CSS = "CSS"
    ELEMENT_REFERENCE = "ELEMENT_REFERENCE"


LOCATOR_PRIORITY: dict[LocatorStrategy, int] = {
    LocatorStrategy.ROLE_NAME: 1,
    LocatorStrategy.LABEL: 2,
    LocatorStrategy.ATTRIBUTE: 3,
    LocatorStrategy.TEXT: 4,
    LocatorStrategy.RELATIVE: 5,
    LocatorStrategy.CSS: 6,
}


class RoleNameLocator(SurfaceModel):
    strategy: Literal[LocatorStrategy.ROLE_NAME] = LocatorStrategy.ROLE_NAME
    role: str = Field(min_length=1)
    name: str = Field(min_length=1)
    exact: bool = True


class LabelLocator(SurfaceModel):
    strategy: Literal[LocatorStrategy.LABEL] = LocatorStrategy.LABEL
    label: str = Field(min_length=1)
    exact: bool = True


class AttributeLocator(SurfaceModel):
    strategy: Literal[LocatorStrategy.ATTRIBUTE] = LocatorStrategy.ATTRIBUTE
    attribute: str = Field(
        pattern=(
            r"^(?:id|name|type|href|inputmode|autocomplete|"
            r"aria-[a-z0-9_-]+|data-[a-z0-9_-]+)$"
        )
    )
    value: str = Field(min_length=1)
    tag: str = Field(default="*", pattern=r"^(?:\*|[a-zA-Z][a-zA-Z0-9-]*)$")


class TextLocator(SurfaceModel):
    strategy: Literal[LocatorStrategy.TEXT] = LocatorStrategy.TEXT
    text: str = Field(min_length=1)
    exact: bool = True


class RelativeLocator(SurfaceModel):
    """Constrain a semantic target to one semantic ancestor."""

    strategy: Literal[LocatorStrategy.RELATIVE] = LocatorStrategy.RELATIVE
    ancestor_role: str = Field(min_length=1)
    ancestor_name: str = Field(min_length=1)
    target_role: str = Field(min_length=1)
    target_name: str | None = None
    ancestor_exact: bool = False
    target_exact: bool = True


class CssLocator(SurfaceModel):
    """An explicitly declared final-fallback selector."""

    strategy: Literal[LocatorStrategy.CSS] = LocatorStrategy.CSS
    selector: str = Field(min_length=1)


class ElementReferenceLocator(SurfaceModel):
    """An ephemeral reference valid only until the next observation."""

    strategy: Literal[LocatorStrategy.ELEMENT_REFERENCE] = (
        LocatorStrategy.ELEMENT_REFERENCE
    )
    reference: str = Field(pattern=r"^e[1-9][0-9]*$")


SemanticLocator = Annotated[
    RoleNameLocator
    | LabelLocator
    | AttributeLocator
    | TextLocator
    | RelativeLocator
    | CssLocator
    | ElementReferenceLocator,
    Field(discriminator="strategy"),
]


class LocatorTarget(SurfaceModel):
    """A primary locator followed by explicitly ordered fallbacks."""

    primary: SemanticLocator
    fallbacks: tuple[SemanticLocator, ...] = ()

    @property
    def candidates(self) -> tuple[SemanticLocator, ...]:
        return (self.primary, *self.fallbacks)


class LocatorMatch(SurfaceModel):
    locator: SemanticLocator
    candidate_index: int = Field(ge=0)
    used_fallback: bool


class StartSessionRequest(SurfaceModel):
    headless: bool = True
    viewport_width: int = Field(default=1280, ge=320, le=3840)
    viewport_height: int = Field(default=800, ge=240, le=2160)
    locale: str = Field(default="en-US", min_length=2, max_length=35)


class SessionResult(SurfaceModel):
    session_id: str
    engine: Literal["chromium"] = "chromium"
    headless: bool


class SessionIdentityResult(SurfaceModel):
    """Opaque identities used to prove a handoff retained one live session."""

    session_id: str = Field(min_length=1)
    browser_id: str = Field(min_length=1)
    context_id: str = Field(min_length=1)
    page_id: str = Field(min_length=1)
    headless: bool


class HumanInteractionType(StrEnum):
    CLICK = "CLICK"
    INPUT = "INPUT"
    CHANGE = "CHANGE"


class HumanInteractionEvent(SurfaceModel):
    timestamp: datetime
    event_type: HumanInteractionType
    target_summary: str = Field(min_length=1, max_length=300)

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Human interaction timestamps must include a timezone")
        return value


class HumanControlResult(SurfaceModel):
    active: bool
    session: SessionIdentityResult
    events: tuple[HumanInteractionEvent, ...] = ()


class NavigateRequest(SurfaceModel):
    url: AnyHttpUrl
    wait_until: Literal["load", "domcontentloaded", "networkidle"] = (
        "domcontentloaded"
    )
    timeout_ms: int = Field(default=10_000, ge=1, le=120_000)


class NavigationResult(SurfaceModel):
    url: str
    title: str
    status_code: int | None


class ObserveRequest(SurfaceModel):
    max_text_chars: int = Field(default=12_000, ge=100, le=50_000)
    max_elements: int = Field(default=100, ge=1, le=500)


class VisibleElement(SurfaceModel):
    """Compact semantic description of a visible, useful page element."""

    reference: str
    tag: str
    interactive: bool
    role: str | None = None
    accessible_name: str | None = None
    label: str | None = None
    text: str | None = None
    stable_attributes: dict[str, str] = Field(default_factory=dict)
    locator_candidates: tuple[SemanticLocator, ...] = ()


class Observation(SurfaceModel):
    current_url: str
    title: str
    visible_text: str
    elements: tuple[VisibleElement, ...]
    captured_at: datetime
    text_truncated: bool = False


class ClickRequest(SurfaceModel):
    target: LocatorTarget
    timeout_ms: int = Field(default=5_000, ge=1, le=120_000)


class InspectTargetRequest(SurfaceModel):
    """Resolve a target and report any navigation destination without acting."""

    target: LocatorTarget
    timeout_ms: int = Field(default=5_000, ge=1, le=120_000)


class TargetInspectionResult(SurfaceModel):
    current_url: str
    match: LocatorMatch
    navigation_url: str | None = Field(default=None, max_length=2_000)


class FillRequest(SurfaceModel):
    target: LocatorTarget
    value: str
    timeout_ms: int = Field(default=5_000, ge=1, le=120_000)


class SurfaceActionResult(SurfaceModel):
    operation: Literal["click", "fill"]
    current_url: str
    match: LocatorMatch


class ExtractTextRequest(SurfaceModel):
    target: LocatorTarget
    timeout_ms: int = Field(default=5_000, ge=1, le=120_000)


class ExtractTextResult(SurfaceModel):
    text: str
    current_url: str
    match: LocatorMatch


class WaitRequest(SurfaceModel):
    duration_ms: int | None = Field(default=None, ge=0, le=120_000)
    target: LocatorTarget | None = None
    state: Literal["attached", "detached", "visible", "hidden"] = "visible"
    timeout_ms: int = Field(default=5_000, ge=1, le=120_000)

    @model_validator(mode="after")
    def require_one_wait_mode(self) -> WaitRequest:
        if (self.duration_ms is None) == (self.target is None):
            raise ValueError("Specify exactly one of duration_ms or target")
        return self


class WaitResult(SurfaceModel):
    current_url: str
    waited_ms: int | None = None
    match: LocatorMatch | None = None


class ScreenshotRequest(SurfaceModel):
    path: Path
    full_page: bool = True


class ScreenshotResult(SurfaceModel):
    path: str
    bytes_written: int = Field(ge=1)
    current_url: str


class CurrentUrlResult(SurfaceModel):
    url: str


class CloseResult(SurfaceModel):
    closed: bool
