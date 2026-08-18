"""FastAPI application for the local synthetic banking interface."""

from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from computer_use_automation.mock_bank.data import get_account, get_member


APP_DIR = Path(__file__).resolve().parent

app = FastAPI(
    title="Northstar Member Services",
    description="Local synthetic banking interface for automation testing.",
)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")


@app.get("/health")
def health() -> dict[str, str]:
    """Return a small readiness response for local tooling."""

    return {"status": "ok", "service": "mock-bank"}


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """Render the internal application home page."""

    return templates.TemplateResponse(request=request, name="home.html")


@app.get("/members/search", response_class=HTMLResponse)
def member_search(
    request: Request,
    member_id: str | None = Query(default=None, max_length=20),
) -> HTMLResponse:
    """Render member search or redirect a submitted lookup."""

    if member_id is None:
        return templates.TemplateResponse(request=request, name="member_search.html")

    normalized_member_id = member_id.strip()
    if not normalized_member_id:
        return templates.TemplateResponse(
            request=request,
            name="member_search.html",
            context={"error": "Enter a member ID before searching."},
            status_code=400,
        )

    return RedirectResponse(
        request.url_for("member_details", member_id=normalized_member_id),
        status_code=303,
    )


@app.get("/members/{member_id}", response_class=HTMLResponse)
def member_details(request: Request, member_id: str) -> HTMLResponse:
    """Render member details, a normal not-found result, or an interstitial."""

    member = get_member(member_id)
    if member is None:
        return templates.TemplateResponse(
            request=request,
            name="member_not_found.html",
            context={"member_id": member_id},
        )

    if member.requires_manual_verification:
        return templates.TemplateResponse(
            request=request,
            name="manual_verification.html",
            context={"member": member},
        )

    return templates.TemplateResponse(
        request=request,
        name="member_details.html",
        context={"member": member},
    )


@app.post(
    "/members/{member_id}/manual-verification",
    response_class=HTMLResponse,
)
def complete_manual_verification(request: Request, member_id: str) -> HTMLResponse:
    """Complete only the deterministic, synthetic operator-verification fixture."""

    member = get_member(member_id)
    if member is None:
        return templates.TemplateResponse(
            request=request,
            name="member_not_found.html",
            context={"member_id": member_id},
        )
    if not member.requires_manual_verification:
        return RedirectResponse(
            request.url_for("member_details", member_id=member_id),
            status_code=303,
        )
    return templates.TemplateResponse(
        request=request,
        name="member_details.html",
        context={"member": member, "manual_verification_completed": True},
    )


@app.get(
    "/members/{member_id}/accounts/{account_type}",
    response_class=HTMLResponse,
)
def account_details(
    request: Request,
    member_id: str,
    account_type: str,
) -> HTMLResponse:
    """Render deterministic account details for a synthetic member."""

    member = get_member(member_id)
    if member is None:
        return templates.TemplateResponse(
            request=request,
            name="member_not_found.html",
            context={"member_id": member_id},
        )

    account = get_account(member, account_type)
    if account is None:
        return templates.TemplateResponse(
            request=request,
            name="account_not_found.html",
            context={"member": member, "account_type": account_type},
            status_code=404,
        )

    return templates.TemplateResponse(
        request=request,
        name="account_details.html",
        context={"member": member, "account": account},
    )
