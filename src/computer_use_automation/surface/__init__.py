"""Technology-neutral UI surface contracts and implementations."""

from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.models import (
    AttributeLocator,
    ClickRequest,
    CssLocator,
    ElementReferenceLocator,
    ExtractTextRequest,
    FillRequest,
    LabelLocator,
    LocatorStrategy,
    LocatorTarget,
    NavigateRequest,
    Observation,
    ObserveRequest,
    RelativeLocator,
    RoleNameLocator,
    ScreenshotRequest,
    StartSessionRequest,
    TextLocator,
    WaitRequest,
)
from computer_use_automation.surface.playwright_adapter import (
    PlaywrightSurfaceAdapter,
)

__all__ = [
    "AttributeLocator",
    "ClickRequest",
    "CssLocator",
    "ElementReferenceLocator",
    "ExtractTextRequest",
    "FillRequest",
    "LabelLocator",
    "LocatorStrategy",
    "LocatorTarget",
    "NavigateRequest",
    "Observation",
    "ObserveRequest",
    "PlaywrightSurfaceAdapter",
    "RelativeLocator",
    "RoleNameLocator",
    "ScreenshotRequest",
    "StartSessionRequest",
    "SurfaceAdapter",
    "TextLocator",
    "WaitRequest",
]
