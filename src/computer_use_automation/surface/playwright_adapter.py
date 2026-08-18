"""Playwright implementation of the technology-neutral surface boundary."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from playwright.async_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    Playwright,
    Error as PlaywrightError,
    async_playwright,
)

from computer_use_automation.surface.adapter import SurfaceAdapter
from computer_use_automation.surface.errors import (
    SessionAlreadyStartedError,
    SessionNotStartedError,
    SurfaceError,
    SurfaceOperationError,
)
from computer_use_automation.surface.locator_resolver import LocatorResolver
from computer_use_automation.surface.models import (
    AttributeLocator,
    ClickRequest,
    CloseResult,
    CurrentUrlResult,
    ExtractTextRequest,
    ExtractTextResult,
    FillRequest,
    LabelLocator,
    NavigateRequest,
    NavigationResult,
    Observation,
    ObserveRequest,
    RoleNameLocator,
    ScreenshotRequest,
    ScreenshotResult,
    SessionResult,
    StartSessionRequest,
    SurfaceActionResult,
    TextLocator,
    VisibleElement,
    WaitRequest,
    WaitResult,
)


_SEMANTIC_ELEMENT_SELECTOR = ",".join(
    (
        "a[href]",
        "button",
        "input",
        "select",
        "textarea",
        "[contenteditable='true']",
        "[tabindex]:not([tabindex='-1'])",
        "[role]",
        "h1",
        "h2",
        "h3",
    )
)

_OBSERVE_ELEMENTS_SCRIPT = r"""
(elements, maxElements) => {
  const clean = (value, limit = 240) => {
    if (!value) return null;
    const compact = String(value).replace(/\s+/g, " ").trim();
    return compact ? compact.slice(0, limit) : null;
  };

  const visible = (element) => {
    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none"
      && style.visibility !== "hidden"
      && rect.width > 0
      && rect.height > 0
      && !element.closest('[aria-hidden="true"]');
  };

  const inferredRole = (element) => {
    const explicit = element.getAttribute("role");
    if (explicit) return explicit;
    const tag = element.tagName.toLowerCase();
    if (tag === "a" && element.hasAttribute("href")) return "link";
    if (tag === "button") return "button";
    if (/^h[1-6]$/.test(tag)) return "heading";
    if (tag === "textarea") return "textbox";
    if (tag === "select") return element.multiple ? "listbox" : "combobox";
    if (tag !== "input") return null;
    const type = (element.getAttribute("type") || "text").toLowerCase();
    const roles = {
      button: "button",
      checkbox: "checkbox",
      email: "textbox",
      number: "spinbutton",
      radio: "radio",
      range: "slider",
      reset: "button",
      search: "searchbox",
      submit: "button",
      tel: "textbox",
      text: "textbox",
      url: "textbox",
    };
    return roles[type] || null;
  };

  const associatedLabel = (element) => {
    if (!element.labels || !element.labels.length) return null;
    return clean(Array.from(element.labels).map((label) => label.innerText).join(" "));
  };

  const accessibleName = (element, label) => {
    const ariaLabel = clean(element.getAttribute("aria-label"));
    if (ariaLabel) return ariaLabel;
    const labelledBy = element.getAttribute("aria-labelledby");
    if (labelledBy) {
      const labelledText = labelledBy
        .split(/\s+/)
        .map((id) => document.getElementById(id))
        .filter(Boolean)
        .map((node) => node.innerText || node.textContent)
        .join(" ");
      if (clean(labelledText)) return clean(labelledText);
    }
    if (label) return label;
    const alt = clean(element.getAttribute("alt"));
    if (alt) return alt;
    const type = (element.getAttribute("type") || "").toLowerCase();
    if (["button", "submit", "reset"].includes(type)) {
      const buttonValue = clean(element.getAttribute("value"));
      if (buttonValue) return buttonValue;
    }
    return clean(element.innerText || element.textContent)
      || clean(element.getAttribute("title"))
      || clean(element.getAttribute("placeholder"));
  };

  const isInteractive = (element) => element.matches(
    'a[href],button,input,select,textarea,[contenteditable="true"],'
      + '[tabindex]:not([tabindex="-1"])'
  );

  const stableAttributes = (element) => {
    const names = [
      "id",
      "name",
      "type",
      "href",
      "inputmode",
      "autocomplete",
      "aria-controls",
      "aria-expanded",
      "aria-haspopup",
    ];
    const result = {};
    for (const name of names) {
      const value = clean(element.getAttribute(name), 500);
      if (value) result[name] = value;
    }
    for (const attribute of element.attributes) {
      if (/^data-(?:action|automation|field|semantic)(?:-|$)/.test(attribute.name)) {
        const value = clean(attribute.value, 500);
        if (value) result[attribute.name] = value;
      }
    }
    return result;
  };

  const result = [];
  elements.forEach((element, candidateIndex) => {
    if (result.length >= maxElements || !visible(element)) return;
    const label = associatedLabel(element);
    result.push({
      candidate_index: candidateIndex,
      tag: element.tagName.toLowerCase(),
      interactive: isInteractive(element),
      role: inferredRole(element),
      accessible_name: accessibleName(element, label),
      label,
      text: clean(element.innerText || element.textContent),
      stable_attributes: stableAttributes(element),
    });
  });
  return result;
}
"""


class PlaywrightSurfaceAdapter(SurfaceAdapter):
    """Own a Chromium session while exposing only typed surface models."""

    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._session_id: str | None = None
        self._element_references: dict[str, Locator] = {}

    async def start_session(self, request: StartSessionRequest) -> SessionResult:
        if self._playwright is not None:
            raise SessionAlreadyStartedError("A surface session is already active")

        playwright = await async_playwright().start()
        try:
            browser = await playwright.chromium.launch(headless=request.headless)
            context = await browser.new_context(
                viewport={
                    "width": request.viewport_width,
                    "height": request.viewport_height,
                },
                locale=request.locale,
            )
            page = await context.new_page()
        except PlaywrightError as exc:
            await playwright.stop()
            raise self._operation_error("start_session", exc) from exc

        self._playwright = playwright
        self._browser = browser
        self._context = context
        self._page = page
        self._session_id = str(uuid4())
        return SessionResult(
            session_id=self._session_id,
            headless=request.headless,
        )

    async def navigate(self, request: NavigateRequest) -> NavigationResult:
        page = self._require_page()
        try:
            response = await page.goto(
                str(request.url),
                wait_until=request.wait_until,
                timeout=request.timeout_ms,
            )
            return NavigationResult(
                url=page.url,
                title=await page.title(),
                status_code=response.status if response is not None else None,
            )
        except PlaywrightError as exc:
            raise self._operation_error("navigate", exc) from exc

    async def observe(self, request: ObserveRequest) -> Observation:
        page = self._require_page()
        try:
            body_text = await page.locator("body").inner_text()
            text_truncated = len(body_text) > request.max_text_chars
            visible_text = body_text[: request.max_text_chars]
            if text_truncated:
                visible_text = f"{visible_text}\n[visible text truncated]"

            candidates = page.locator(_SEMANTIC_ELEMENT_SELECTOR)
            raw_elements: list[dict[str, Any]] = await candidates.evaluate_all(
                _OBSERVE_ELEMENTS_SCRIPT,
                request.max_elements,
            )

            self._element_references.clear()
            elements: list[VisibleElement] = []
            for number, raw in enumerate(raw_elements, start=1):
                reference = f"e{number}"
                self._element_references[reference] = candidates.nth(
                    raw["candidate_index"]
                )
                elements.append(self._visible_element(reference, raw))

            return Observation(
                current_url=page.url,
                title=await page.title(),
                visible_text=visible_text,
                elements=tuple(elements),
                captured_at=datetime.now(UTC),
                text_truncated=text_truncated,
            )
        except PlaywrightError as exc:
            raise self._operation_error("observe", exc) from exc

    async def click(self, request: ClickRequest) -> SurfaceActionResult:
        page = self._require_page()
        try:
            resolved = await self._resolver(page).resolve(
                request.target,
                request.timeout_ms,
            )
            await resolved.element.click(timeout=request.timeout_ms)
            return SurfaceActionResult(
                operation="click",
                current_url=page.url,
                match=resolved.match,
            )
        except SurfaceError:
            raise
        except PlaywrightError as exc:
            raise self._operation_error("click", exc) from exc

    async def fill(self, request: FillRequest) -> SurfaceActionResult:
        page = self._require_page()
        try:
            resolved = await self._resolver(page).resolve(
                request.target,
                request.timeout_ms,
            )
            await resolved.element.fill(request.value, timeout=request.timeout_ms)
            return SurfaceActionResult(
                operation="fill",
                current_url=page.url,
                match=resolved.match,
            )
        except SurfaceError:
            raise
        except PlaywrightError as exc:
            raise self._operation_error("fill", exc) from exc

    async def extract_text(self, request: ExtractTextRequest) -> ExtractTextResult:
        page = self._require_page()
        try:
            resolved = await self._resolver(page).resolve(
                request.target,
                request.timeout_ms,
            )
            return ExtractTextResult(
                text=(await resolved.element.inner_text()).strip(),
                current_url=page.url,
                match=resolved.match,
            )
        except SurfaceError:
            raise
        except PlaywrightError as exc:
            raise self._operation_error("extract_text", exc) from exc

    async def wait(self, request: WaitRequest) -> WaitResult:
        page = self._require_page()
        try:
            if request.duration_ms is not None:
                await page.wait_for_timeout(request.duration_ms)
                return WaitResult(
                    current_url=page.url,
                    waited_ms=request.duration_ms,
                )

            if request.target is None:
                raise ValueError("WaitRequest validation did not provide a target")
            resolved = await self._resolver(page).resolve(
                request.target,
                request.timeout_ms,
            )
            await resolved.element.wait_for(
                state=request.state,
                timeout=request.timeout_ms,
            )
            return WaitResult(current_url=page.url, match=resolved.match)
        except SurfaceError:
            raise
        except PlaywrightError as exc:
            raise self._operation_error("wait", exc) from exc

    async def screenshot(self, request: ScreenshotRequest) -> ScreenshotResult:
        page = self._require_page()
        output_path = request.path.expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            image_bytes = await page.screenshot(
                path=str(output_path),
                full_page=request.full_page,
            )
            return ScreenshotResult(
                path=str(output_path),
                bytes_written=len(image_bytes),
                current_url=page.url,
            )
        except PlaywrightError as exc:
            raise self._operation_error("screenshot", exc) from exc

    async def current_url(self) -> CurrentUrlResult:
        return CurrentUrlResult(url=self._require_page().url)

    async def close(self) -> CloseResult:
        if self._playwright is None:
            return CloseResult(closed=False)

        context = self._context
        browser = self._browser
        playwright = self._playwright
        self._element_references.clear()
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._session_id = None

        try:
            if context is not None:
                await context.close()
            if browser is not None:
                await browser.close()
            await playwright.stop()
        except PlaywrightError as exc:
            raise self._operation_error("close", exc) from exc
        return CloseResult(closed=True)

    def _require_page(self) -> Page:
        if self._page is None:
            raise SessionNotStartedError("Start a surface session before operating it")
        return self._page

    def _resolver(self, page: Page) -> LocatorResolver:
        return LocatorResolver(page, self._element_references)

    @staticmethod
    def _operation_error(operation: str, exc: PlaywrightError) -> SurfaceOperationError:
        summary = str(exc).splitlines()[0] or type(exc).__name__
        return SurfaceOperationError(f"{operation} failed: {summary}")

    @staticmethod
    def _visible_element(reference: str, raw: dict[str, Any]) -> VisibleElement:
        locator_candidates = []
        role = raw.get("role")
        accessible_name = raw.get("accessible_name")
        label = raw.get("label")
        text = raw.get("text")
        stable_attributes: dict[str, str] = raw.get("stable_attributes", {})

        if role and accessible_name:
            locator_candidates.append(
                RoleNameLocator(role=role, name=accessible_name)
            )
        if label:
            locator_candidates.append(LabelLocator(label=label))
        attribute_order = [
            "id",
            "name",
            *sorted(
                attribute
                for attribute in stable_attributes
                if attribute.startswith("data-")
            ),
            "href",
        ]
        for attribute in attribute_order:
            value = stable_attributes.get(attribute)
            if value:
                locator_candidates.append(
                    AttributeLocator(
                        tag=raw["tag"],
                        attribute=attribute,
                        value=value,
                    )
                )
                break
        if text and len(text) <= 120:
            locator_candidates.append(TextLocator(text=text))

        return VisibleElement(
            reference=reference,
            tag=raw["tag"],
            interactive=raw["interactive"],
            role=role,
            accessible_name=accessible_name,
            label=label,
            text=text,
            stable_attributes=stable_attributes,
            locator_candidates=tuple(locator_candidates),
        )
