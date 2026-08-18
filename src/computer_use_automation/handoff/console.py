"""Minimal server-rendered operator console for an active handoff."""

from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from computer_use_automation.handoff.manager import HandoffStateError
from computer_use_automation.handoff.models import (
    ControlState,
    Controller,
    HandoffResolution,
    InterventionRequest,
)
from computer_use_automation.handoff.store import (
    FilesystemHandoffStore,
    StoredIntervention,
)


APP_DIR = Path(__file__).resolve().parent


class OperatorBackend(Protocol):
    @property
    def active_intervention(self) -> InterventionRequest | None: ...

    @property
    def state(self) -> ControlState: ...

    async def resume(self, run_id: str) -> None: ...

    async def abort(self, run_id: str) -> None: ...


class FilesystemOperatorBackend:
    """Console backend for a replay process sharing only runtime state files."""

    def __init__(self, store: FilesystemHandoffStore) -> None:
        self._store = store

    @property
    def active_intervention(self) -> InterventionRequest | None:
        active = self._store.read_active()
        return active.intervention if active is not None else None

    @property
    def state(self) -> ControlState:
        active = self._store.read_active()
        return (
            active.control_state
            if active is not None
            else ControlState.AUTOMATION_CONTROL
        )

    async def resume(self, run_id: str) -> None:
        stored = self._require_human_control(run_id)
        self._store.request_resolution(run_id, HandoffResolution.RESUMED)
        self._store.publish(
            stored.intervention.model_copy(
                update={"current_controller": Controller.AUTOMATION}
            ),
            ControlState.RESUME_REQUESTED,
        )

    async def abort(self, run_id: str) -> None:
        stored = self._require_human_control(run_id)
        self._store.request_resolution(run_id, HandoffResolution.ABORTED)
        self._store.publish(
            stored.intervention.model_copy(
                update={"current_controller": Controller.NONE}
            ),
            ControlState.ABORTED,
        )

    def _require_human_control(self, run_id: str) -> StoredIntervention:
        stored = self._store.read(run_id)
        if stored is None:
            raise HandoffStateError("No matching intervention is active")
        if stored.control_state is not ControlState.HUMAN_CONTROL:
            raise HandoffStateError("The intervention is not under human control")
        return stored


def create_operator_app(manager: OperatorBackend) -> FastAPI:
    app = FastAPI(title="Computer-Use Operator Console")
    templates = Jinja2Templates(directory=APP_DIR / "templates")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "operator-console"}

    @app.get("/operator", response_class=HTMLResponse)
    async def operator_home(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="operator.html",
            context={
                "intervention": manager.active_intervention,
                "control_state": manager.state,
            },
        )

    @app.get("/operator/runs/{run_id}", response_class=HTMLResponse)
    async def operator_run(request: Request, run_id: str) -> HTMLResponse:
        intervention = _matching_intervention(manager, run_id)
        return templates.TemplateResponse(
            request=request,
            name="operator.html",
            context={
                "intervention": intervention,
                "control_state": manager.state,
            },
        )

    @app.get("/operator/runs/{run_id}/screenshot")
    async def intervention_screenshot(run_id: str) -> FileResponse:
        intervention = _matching_intervention(manager, run_id)
        if intervention.screenshot_path is None:
            raise HTTPException(status_code=404, detail="No screenshot is available")
        path = Path(intervention.screenshot_path)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Screenshot is unavailable")
        return FileResponse(path, media_type="image/png")

    @app.post("/operator/runs/{run_id}/resume")
    async def resume(run_id: str) -> RedirectResponse:
        try:
            await manager.resume(run_id)
        except HandoffStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return RedirectResponse(f"/operator/runs/{run_id}", status_code=303)

    @app.post("/operator/runs/{run_id}/abort")
    async def abort(run_id: str) -> RedirectResponse:
        try:
            await manager.abort(run_id)
        except HandoffStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return RedirectResponse(f"/operator/runs/{run_id}", status_code=303)

    return app


def _matching_intervention(
    manager: OperatorBackend,
    run_id: str,
) -> InterventionRequest:
    intervention = manager.active_intervention
    if intervention is None or intervention.run_id != run_id:
        raise HTTPException(status_code=404, detail="Intervention not found")
    return intervention
