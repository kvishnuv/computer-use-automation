"""Abstract UI surface boundary used by higher-level automation code."""

from abc import ABC, abstractmethod

from computer_use_automation.surface.models import (
    ClickRequest,
    CloseResult,
    CurrentUrlResult,
    ExtractTextRequest,
    ExtractTextResult,
    FillRequest,
    HumanControlResult,
    InspectTargetRequest,
    NavigateRequest,
    NavigationResult,
    Observation,
    ObserveRequest,
    ScreenshotRequest,
    ScreenshotResult,
    SessionIdentityResult,
    SessionResult,
    StartSessionRequest,
    SurfaceActionResult,
    TargetInspectionResult,
    WaitRequest,
    WaitResult,
)


class SurfaceAdapter(ABC):
    """Technology-neutral asynchronous interface for a live UI session."""

    @abstractmethod
    async def start_session(self, request: StartSessionRequest) -> SessionResult:
        """Start and retain one live surface session."""

    @abstractmethod
    async def navigate(self, request: NavigateRequest) -> NavigationResult:
        """Navigate the live surface to a URL."""

    @abstractmethod
    async def observe(self, request: ObserveRequest) -> Observation:
        """Return compact visible, semantic state without implementation objects."""

    @abstractmethod
    async def inspect_target(
        self,
        request: InspectTargetRequest,
    ) -> TargetInspectionResult:
        """Resolve a target and disclose its navigation destination without acting."""

    @abstractmethod
    async def click(self, request: ClickRequest) -> SurfaceActionResult:
        """Click one unambiguous semantic target."""

    @abstractmethod
    async def fill(self, request: FillRequest) -> SurfaceActionResult:
        """Fill one unambiguous semantic target."""

    @abstractmethod
    async def extract_text(self, request: ExtractTextRequest) -> ExtractTextResult:
        """Extract rendered text from one unambiguous semantic target."""

    @abstractmethod
    async def wait(self, request: WaitRequest) -> WaitResult:
        """Wait for a bounded duration or declared element state."""

    @abstractmethod
    async def screenshot(self, request: ScreenshotRequest) -> ScreenshotResult:
        """Capture the current surface to a declared local path."""

    @abstractmethod
    async def current_url(self) -> CurrentUrlResult:
        """Return the current surface URL."""

    async def session_identity(self) -> SessionIdentityResult:
        """Return opaque identities for same-session handoff verification."""

        raise NotImplementedError("This surface does not support human handoff")

    async def begin_human_control(self) -> HumanControlResult:
        """Enable safe human-interaction instrumentation on the live surface."""

        raise NotImplementedError("This surface does not support human handoff")

    async def end_human_control(self) -> HumanControlResult:
        """Disable instrumentation and return value-free human interaction events."""

        raise NotImplementedError("This surface does not support human handoff")

    @abstractmethod
    async def close(self) -> CloseResult:
        """Close the retained live session."""
