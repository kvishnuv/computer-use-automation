import asyncio
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from computer_use_automation.surface import (
    AttributeLocator,
    ClickRequest,
    ElementReferenceLocator,
    ExtractTextRequest,
    FillRequest,
    LabelLocator,
    LocatorTarget,
    NavigateRequest,
    ObserveRequest,
    PlaywrightSurfaceAdapter,
    RelativeLocator,
    RoleNameLocator,
    ScreenshotRequest,
    StartSessionRequest,
    TextLocator,
    WaitRequest,
)
from computer_use_automation.surface.errors import (
    AmbiguousLocatorError,
    LocatorNotFoundError,
)


@pytest.fixture(scope="module")
def live_bank_url() -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "computer_use_automation.mock_bank.app:app",
            "--app-dir",
            "src",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                output = process.communicate()[0]
                pytest.fail(f"Mock bank exited during startup:\n{output}")
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=0.25) as reply:
                    if reply.status == 200:
                        break
            except OSError:
                time.sleep(0.05)
        else:
            pytest.fail("Timed out waiting for the mock bank test server")

        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_playwright_surface_completes_member_balance_flow(
    live_bank_url: str,
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        adapter = PlaywrightSurfaceAdapter()
        session = await adapter.start_session(StartSessionRequest(headless=True))
        assert session.engine == "chromium"

        try:
            navigation = await adapter.navigate(NavigateRequest(url=live_bank_url))
            assert navigation.status_code == 200

            home = await adapter.observe(ObserveRequest())
            assert "Member Services Home" in home.visible_text
            open_search = next(
                element
                for element in home.elements
                if element.accessible_name == "Open Member Search"
            )
            assert open_search.role == "link"
            assert open_search.reference.startswith("e")
            assert open_search.locator_candidates[0].strategy.value == "ROLE_NAME"
            assert "Member Services Home" in home.model_dump_json()

            open_result = await adapter.click(
                ClickRequest(
                    target=LocatorTarget(
                        primary=ElementReferenceLocator(
                            reference=open_search.reference
                        )
                    )
                )
            )
            assert open_result.match.used_fallback is False

            fill_result = await adapter.fill(
                FillRequest(
                    target=LocatorTarget(
                        primary=LabelLocator(label="Member ID"),
                        fallbacks=(
                            AttributeLocator(
                                tag="input",
                                attribute="name",
                                value="member_id",
                            ),
                        ),
                    ),
                    value="12345",
                )
            )
            assert fill_result.match.used_fallback is False

            search_result = await adapter.click(
                ClickRequest(
                    target=LocatorTarget(
                        primary=RoleNameLocator(
                            role="button",
                            name="Missing preferred button",
                        ),
                        fallbacks=(
                            RoleNameLocator(role="button", name="Search"),
                        ),
                    )
                )
            )
            assert search_result.match.used_fallback is True
            await adapter.wait(
                WaitRequest(
                    target=LocatorTarget(
                        primary=RoleNameLocator(
                            role="heading",
                            name="Member Details",
                        )
                    )
                )
            )

            member = await adapter.observe(ObserveRequest())
            assert "Test Member" in member.visible_text
            assert "Savings" in member.visible_text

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
                        ),
                        fallbacks=(TextLocator(text="USD 12750.42"),),
                    )
                )
            )
            assert balance.text == "USD 12750.42"
            assert balance.match.used_fallback is False

            screenshot = await adapter.screenshot(
                ScreenshotRequest(path=tmp_path / "savings-balance.png")
            )
            assert Path(screenshot.path).read_bytes().startswith(b"\x89PNG")

            current = await adapter.current_url()
            assert current.url.endswith("/members/12345/accounts/savings")

            with pytest.raises(AmbiguousLocatorError):
                await adapter.extract_text(
                    ExtractTextRequest(
                        target=LocatorTarget(
                            primary=RoleNameLocator(role="link", name="Home")
                        ),
                        timeout_ms=100,
                    )
                )

            with pytest.raises(LocatorNotFoundError):
                await adapter.extract_text(
                    ExtractTextRequest(
                        target=LocatorTarget(
                            primary=TextLocator(text="Definitely not present")
                        ),
                        timeout_ms=100,
                    )
                )
        finally:
            closed = await adapter.close()
            assert closed.closed is True

    asyncio.run(scenario())
