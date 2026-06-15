"""Optional headless rendering for JavaScript-heavy (client-side rendered) sites.

A plain `requests` fetch only sees the server's initial HTML. Single-page apps
(React/Vue/Angular and friends) ship a near-empty shell and build the page in
the browser, so `requests` gets almost no text. This module runs a real headless
browser (Playwright/Chromium) to execute that JavaScript and return the rendered
DOM.

It is deliberately OPTIONAL and lazy:
- Playwright is not a base dependency. `is_available()` reports whether it can be
  used, and ingestion degrades gracefully (and keeps the low_content flag) when
  it can't.
- The browser is launched once per ingest run and reused across pages, then
  closed, so we pay startup cost at most once.
"""

from __future__ import annotations

from typing import Optional

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 smb-pe-matcher/0.1"
)

# Wait strategy: let the network settle so client-rendered content is present.
DEFAULT_TIMEOUT_MS = 15_000
SETTLE_MS = 600  # small extra wait for late hydration after networkidle


def is_available() -> bool:
    """True if the Playwright package is importable.

    Note: this does not guarantee the Chromium binary is installed (run
    `playwright install chromium`). Actual launch failures are handled by
    HeadlessRenderer.start(), which raises a clear error the caller catches.
    """
    try:
        import playwright  # noqa: F401  (import-only probe)

        return True
    except ImportError:
        return False


class HeadlessRenderer:
    """A reusable headless Chromium session. Start once, fetch many, then stop."""

    def __init__(
        self,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        wait_until: str = "networkidle",
    ) -> None:
        self.timeout_ms = timeout_ms
        self.wait_until = wait_until
        self._pw = None
        self._browser = None

    def start(self) -> None:
        """Launch the browser. Raises RuntimeError if Playwright/Chromium is missing."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - guarded by is_available()
            raise RuntimeError(
                "Playwright is not installed. Install requirements-render.txt "
                "and run `playwright install chromium`."
            ) from exc
        try:
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
        except Exception as exc:
            self.stop()
            raise RuntimeError(
                "Could not launch headless Chromium. Run `playwright install "
                f"chromium`. Underlying error: {exc}"
            ) from exc

    def fetch(self, url: str) -> Optional[str]:
        """Render one URL and return its full HTML, or None on any error."""
        if self._browser is None:
            return None
        page = None
        try:
            page = self._browser.new_page(user_agent=USER_AGENT)
            page.goto(url, timeout=self.timeout_ms, wait_until=self.wait_until)
            page.wait_for_timeout(SETTLE_MS)
            return page.content()
        except Exception:
            # A single page failing to render must never abort the run.
            return None
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass

    def stop(self) -> None:
        """Close the browser and Playwright cleanly; never raises."""
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        finally:
            self._browser = None
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        finally:
            self._pw = None
