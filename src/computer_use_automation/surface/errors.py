"""Surface-layer errors that do not expose implementation objects."""


class SurfaceError(RuntimeError):
    """Base error raised by a surface adapter."""

    code = "SURFACE_ERROR"


class SessionAlreadyStartedError(SurfaceError):
    code = "SESSION_ALREADY_STARTED"


class SessionNotStartedError(SurfaceError):
    code = "SESSION_NOT_STARTED"


class LocatorNotFoundError(SurfaceError):
    code = "LOCATOR_NOT_FOUND"


class AmbiguousLocatorError(SurfaceError):
    code = "AMBIGUOUS_LOCATOR"


class SurfaceOperationError(SurfaceError):
    code = "SURFACE_OPERATION_FAILED"
