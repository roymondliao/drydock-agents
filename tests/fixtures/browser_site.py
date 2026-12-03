"""Click the fixture page with the project's host Playwright installation."""

import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright


def verify(url: str) -> None:
    with sync_playwright() as playwright:
        with playwright.chromium.launch(
            headless=True,
            executable_path=os.environ.get("DRY_WORKER_TEST_BROWSER_EXECUTABLE"),
        ) as browser:
            context = browser.new_context()
            context.tracing.start(screenshots=True, snapshots=True)
            try:
                page = context.new_page()
                page.goto(url)
                page.get_by_role("button", name="Log in").click()
                result = page.locator("#result")
                print(
                    f"CHROMIUM={browser.version} LOGIN={result.inner_text()}",
                    flush=True,
                )
                expect(result).to_have_text("Login ready", timeout=500)
            finally:
                if destination := os.environ.get("DRY_WORKER_BROWSER_ARTIFACTS"):
                    context.tracing.stop(path=Path(destination) / "trace.zip")


if __name__ == "__main__":
    print(f"CWD={Path.cwd()} ARGV={sys.argv[1:]!r}", flush=True)
    if base_url := os.environ.get("BROWSER_FIXTURE_BASE_URL"):
        verify(f"{base_url}/{sys.argv[1]}")
    else:
        handler = partial(SimpleHTTPRequestHandler, directory=Path.cwd())
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                verify(f"http://127.0.0.1:{server.server_port}/")
            finally:
                server.shutdown()
                thread.join()
