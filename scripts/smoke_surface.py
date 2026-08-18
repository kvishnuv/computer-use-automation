"""Run the real-browser SurfaceAdapter smoke flow against the local fake bank."""

import asyncio
import json
from pathlib import Path

from computer_use_automation.surface import (
    ClickRequest,
    ExtractTextRequest,
    FillRequest,
    LabelLocator,
    LocatorTarget,
    NavigateRequest,
    PlaywrightSurfaceAdapter,
    RelativeLocator,
    RoleNameLocator,
    ScreenshotRequest,
    StartSessionRequest,
    WaitRequest,
)


async def run_smoke() -> dict[str, str | int]:
    adapter = PlaywrightSurfaceAdapter()
    await adapter.start_session(StartSessionRequest(headless=True))
    try:
        await adapter.navigate(NavigateRequest(url="http://127.0.0.1:8000/"))
        await adapter.click(
            ClickRequest(
                target=LocatorTarget(
                    primary=RoleNameLocator(
                        role="link",
                        name="Open Member Search",
                    )
                )
            )
        )
        await adapter.fill(
            FillRequest(
                target=LocatorTarget(
                    primary=LabelLocator(label="Member ID")
                ),
                value="12345",
            )
        )
        await adapter.click(
            ClickRequest(
                target=LocatorTarget(
                    primary=RoleNameLocator(role="button", name="Search")
                )
            )
        )
        await adapter.wait(
            WaitRequest(
                target=LocatorTarget(
                    primary=RoleNameLocator(role="heading", name="Member Details")
                )
            )
        )
        await adapter.click(
            ClickRequest(
                target=LocatorTarget(
                    primary=RoleNameLocator(
                        role="link",
                        name="View Savings Account",
                    )
                )
            )
        )
        balance = await adapter.extract_text(
            ExtractTextRequest(
                target=LocatorTarget(
                    primary=RelativeLocator(
                        ancestor_role="row",
                        ancestor_name="Current balance",
                        target_role="cell",
                    )
                )
            )
        )
        screenshot = await adapter.screenshot(
            ScreenshotRequest(path=Path("runtime/surface-smoke.png"))
        )
        current_url = await adapter.current_url()
        return {
            "balance": balance.text,
            "current_url": current_url.url,
            "screenshot": screenshot.path,
            "screenshot_bytes": screenshot.bytes_written,
        }
    finally:
        await adapter.close()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_smoke()), indent=2))
