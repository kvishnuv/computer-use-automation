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
    HumanControlResult,
    HumanInteractionEvent,
    HumanInteractionType,
    InspectTargetRequest,
    LabelLocator,
    NavigateRequest,
    NavigationResult,
    Observation,
    ObserveRequest,
    RoleNameLocator,
    ScreenshotRequest,
    ScreenshotResult,
    SessionIdentityResult,
    SessionResult,
    StartSessionRequest,
    SurfaceActionResult,
    TargetInspectionResult,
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
        "th[scope='row']",
        "td",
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
    if (tag === "th" && element.getAttribute("scope") === "row") return "rowheader";
    if (tag === "td") return "cell";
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
    if (
      element.matches("th,td")
      && element.querySelector(
        'a[href],button,input,select,textarea,[contenteditable="true"],'
          + '[tabindex]:not([tabindex="-1"])'
      )
    ) return;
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

_INSTALL_HUMAN_LISTENERS_SCRIPT = r"""
() => {
  if (window.__cuaHumanListenersInstalled) {
    window.__cuaHumanControlActive = true;
    return;
  }
  window.__cuaHumanListenersInstalled = true;
  window.__cuaHumanControlActive = true;

  const clean = (value, limit = 180) => {
    if (!value) return null;
    const compact = String(value).replace(/\s+/g, " ").trim();
    return compact ? compact.slice(0, limit) : null;
  };
  const describe = (target) => {
    if (!(target instanceof Element)) return "page control";
    const tag = target.tagName.toLowerCase();
    const role = clean(target.getAttribute("role"));
    const acceptsUserText = target.matches(
      'input,textarea,select,[contenteditable="true"],[role="textbox"],'
        + '[role="searchbox"],[role="combobox"]'
    );
    const label = target.labels && target.labels.length
      ? clean(Array.from(target.labels).map((item) => item.innerText).join(" "))
      : null;
    const name = clean(target.getAttribute("aria-label"))
      || label
      || (acceptsUserText ? null : clean(target.innerText || target.textContent))
      || clean(target.getAttribute("name"))
      || clean(target.getAttribute("id"))
      || (acceptsUserText ? "unlabelled input control" : null);
    return [tag, role ? `role=${role}` : null, name ? `name=${name}` : null]
      .filter(Boolean)
      .join(" ");
  };
  for (const eventType of ["click", "input", "change"]) {
    document.addEventListener(eventType, (event) => {
      if (!window.__cuaHumanControlActive) return;
      window.__cuaRecordHumanEvent({
        event_type: eventType.toUpperCase(),
        target_summary: describe(event.target),
      });
    }, true);
  }
}
"""

_DISABLE_HUMAN_LISTENERS_SCRIPT = (
    "() => { window.__cuaHumanControlActive = false; }"
)

_INSPECT_NAVIGATION_TARGET_SCRIPT = r"""
(element) => {
  if (element instanceof HTMLAnchorElement && element.href) {
    return element.href;
  }
  const explicitAction = element.getAttribute("formaction");
  if (explicitAction) {
    return new URL(explicitAction, document.baseURI).href;
  }
  const type = (element.getAttribute("type") || "").toLowerCase();
  const submitsForm = element instanceof HTMLButtonElement
    || (element instanceof HTMLInputElement && ["submit", "image"].includes(type));
  if (submitsForm && element.form) {
    return element.form.action || document.location.href;
  }
  return null;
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
        self._browser_id: str | None = None
        self._context_id: str | None = None
        self._page_id: str | None = None
        self._headless: bool | None = None
        self._element_references: dict[str, Locator] = {}
        self._human_control_active = False
        self._human_events: list[HumanInteractionEvent] = []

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
            await page.expose_binding(
                "__cuaRecordHumanEvent",
                self._record_human_event,
            )
            page.on("domcontentloaded", self._on_dom_content_loaded)
        except PlaywrightError as exc:
            await playwright.stop()
            raise self._operation_error("start_session", exc) from exc

        self._playwright = playwright
        self._browser = browser
        self._context = context
        self._page = page
        self._session_id = str(uuid4())
        self._browser_id = f"browser-{uuid4().hex}"
        self._context_id = f"context-{uuid4().hex}"
        self._page_id = f"page-{uuid4().hex}"
        self._headless = request.headless
        return SessionResult(
            session_id=self._session_id,
            headless=request.headless,
        )

    async def navigate(self, request: NavigateRequest) -> NavigationResult:
        self._require_automation_control("navigate")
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
        self._require_automation_control("observe")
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

    async def inspect_target(
        self,
        request: InspectTargetRequest,
    ) -> TargetInspectionResult:
        self._require_automation_control("inspect_target")
        page = self._require_page()
        try:
            resolved = await self._resolver(page).resolve(
                request.target,
                request.timeout_ms,
            )
            navigation_url = await resolved.element.evaluate(
                _INSPECT_NAVIGATION_TARGET_SCRIPT
            )
            return TargetInspectionResult(
                current_url=page.url,
                match=resolved.match,
                navigation_url=navigation_url,
            )
        except SurfaceError:
            raise
        except PlaywrightError as exc:
            raise self._operation_error("inspect_target", exc) from exc

    async def click(self, request: ClickRequest) -> SurfaceActionResult:
        self._require_automation_control("click")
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
        self._require_automation_control("fill")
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
        self._require_automation_control("extract_text")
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
        self._require_automation_control("wait")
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
        self._require_automation_control("screenshot")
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

    async def session_identity(self) -> SessionIdentityResult:
        self._require_page()
        if any(
            value is None
            for value in (
                self._session_id,
                self._browser_id,
                self._context_id,
                self._page_id,
                self._headless,
            )
        ):
            raise SessionNotStartedError("The live session identity is unavailable")
        return SessionIdentityResult(
            session_id=self._session_id,
            browser_id=self._browser_id,
            context_id=self._context_id,
            page_id=self._page_id,
            headless=self._headless,
        )

    async def begin_human_control(self) -> HumanControlResult:
        page = self._require_page()
        identity = await self.session_identity()
        if identity.headless:
            raise SurfaceOperationError(
                "human handoff requires a headful browser session"
            )
        self._human_events.clear()
        self._human_control_active = True
        try:
            await page.evaluate(_INSTALL_HUMAN_LISTENERS_SCRIPT)
        except PlaywrightError as exc:
            self._human_control_active = False
            raise self._operation_error("begin_human_control", exc) from exc
        return HumanControlResult(active=True, session=identity)

    async def end_human_control(self) -> HumanControlResult:
        page = self._require_page()
        identity = await self.session_identity()
        try:
            await page.evaluate(_DISABLE_HUMAN_LISTENERS_SCRIPT)
        except PlaywrightError as exc:
            self._human_control_active = False
            raise self._operation_error("end_human_control", exc) from exc
        self._human_control_active = False
        events = tuple(self._human_events)
        self._human_events.clear()
        return HumanControlResult(
            active=False,
            session=identity,
            events=events,
        )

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
        self._browser_id = None
        self._context_id = None
        self._page_id = None
        self._headless = None
        self._human_control_active = False
        self._human_events.clear()

        try:
            if context is not None:
                await context.close()
            if browser is not None:
                await browser.close()
            await playwright.stop()
        except PlaywrightError as exc:
            raise self._operation_error("close", exc) from exc
        return CloseResult(closed=True)

    def _record_human_event(self, _source: object, payload: object) -> None:
        if not self._human_control_active or not isinstance(payload, dict):
            return
        try:
            event = HumanInteractionEvent(
                timestamp=datetime.now(UTC),
                event_type=HumanInteractionType(str(payload.get("event_type"))),
                target_summary=str(payload.get("target_summary", "page control"))[:300],
            )
        except (TypeError, ValueError):
            return
        self._human_events.append(event)

    async def _on_dom_content_loaded(self) -> None:
        if not self._human_control_active or self._page is None:
            return
        try:
            await self._page.evaluate(_INSTALL_HUMAN_LISTENERS_SCRIPT)
        except PlaywrightError:
            # A navigation may replace the document again; resume revalidation
            # still detects the final page and retained session identity.
            return

    def _require_page(self) -> Page:
        if self._page is None:
            raise SessionNotStartedError("Start a surface session before operating it")
        return self._page

    def _require_automation_control(self, operation: str) -> None:
        if self._human_control_active:
            raise SurfaceOperationError(
                f"{operation} is paused while the human controls the live surface"
            )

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
