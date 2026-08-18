"""Playwright-backed resolution of implementation-neutral semantic locators."""

import asyncio
import json
from dataclasses import dataclass

from playwright.async_api import Locator, Page

from computer_use_automation.surface.errors import (
    AmbiguousLocatorError,
    LocatorNotFoundError,
)
from computer_use_automation.surface.models import (
    AttributeLocator,
    CssLocator,
    ElementReferenceLocator,
    LabelLocator,
    LocatorMatch,
    LocatorTarget,
    RelativeLocator,
    RoleNameLocator,
    SemanticLocator,
    TextLocator,
)


@dataclass(frozen=True)
class ResolvedLocator:
    """Internal Playwright locator paired with its public match metadata."""

    element: Locator
    match: LocatorMatch


class LocatorResolver:
    """Resolve primary then fallback locators, rejecting ambiguous matches."""

    def __init__(
        self,
        page: Page,
        element_references: dict[str, Locator],
    ) -> None:
        self._page = page
        self._element_references = element_references

    async def resolve(
        self,
        target: LocatorTarget,
        timeout_ms: int,
    ) -> ResolvedLocator:
        deadline = asyncio.get_running_loop().time() + (timeout_ms / 1000)

        while True:
            for index, locator in enumerate(target.candidates):
                element = self._to_playwright(locator)
                count = await element.count()
                if count > 1:
                    raise AmbiguousLocatorError(
                        f"Locator candidate {index} matched {count} elements"
                    )
                if count == 1:
                    return ResolvedLocator(
                        element=element,
                        match=LocatorMatch(
                            locator=locator,
                            candidate_index=index,
                            used_fallback=index > 0,
                        ),
                    )

            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise LocatorNotFoundError(
                    f"No locator candidate matched within {timeout_ms} ms"
                )
            await self._page.wait_for_timeout(min(100, int(remaining * 1000)))

    def _to_playwright(self, locator: SemanticLocator) -> Locator:
        if isinstance(locator, RoleNameLocator):
            return self._page.get_by_role(
                locator.role,
                name=locator.name,
                exact=locator.exact,
            )
        if isinstance(locator, LabelLocator):
            return self._page.get_by_label(locator.label, exact=locator.exact)
        if isinstance(locator, AttributeLocator):
            selector = (
                f"{locator.tag}[{locator.attribute}={json.dumps(locator.value)}]"
            )
            return self._page.locator(selector)
        if isinstance(locator, TextLocator):
            return self._page.get_by_text(locator.text, exact=locator.exact)
        if isinstance(locator, RelativeLocator):
            ancestor = self._page.get_by_role(
                locator.ancestor_role,
                name=locator.ancestor_name,
                exact=locator.ancestor_exact,
            )
            return ancestor.get_by_role(
                locator.target_role,
                name=locator.target_name,
                exact=locator.target_exact,
            )
        if isinstance(locator, CssLocator):
            return self._page.locator(locator.selector)
        if isinstance(locator, ElementReferenceLocator):
            try:
                return self._element_references[locator.reference]
            except KeyError as exc:
                raise LocatorNotFoundError(
                    f"Unknown or expired element reference: {locator.reference}"
                ) from exc
        raise TypeError(f"Unsupported locator model: {type(locator).__name__}")
