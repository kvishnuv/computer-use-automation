"""Abstract UI surface boundary used by higher-level automation code."""

from abc import ABC, abstractmethod

from computer_use_automation.surface.models import (
    ClickRequest,
    CloseResult,
    CurrentUrlResult,
    ExtractTextRequest,
    ExtractTextResult,
    FillRequest,
    NavigateRequest,
    NavigationResult,
    Observation,
    ObserveRequest,
    ScreenshotRequest,
    ScreenshotResult,
    SessionResult,
    StartSessionRequest,
    SurfaceActionResult,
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

    @abstractmethod
    async def close(self) -> CloseResult:
        """Close the retained live session."""
