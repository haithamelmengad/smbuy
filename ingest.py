"""Website ingestion: fetch and clean a small set of high-signal pages.

Reads one source (the company website) at one moment. It fetches the homepage,
discovers a few internal pages that tend to carry business-relevant text
(about, services, products, industries, locations, contact), strips boilerplate,
and returns cleaned text plus the list of pages actually fetched. Network
errors never abort the run — they are skipped and the pipeline keeps going.

Client-side-rendered (SPA) sites: a plain requests fetch only sees the server's
initial HTML, which for a React/Vue/Angular app is a near-empty shell. To handle
those, ingestion can fall back to a headless browser (see render.py) that
executes the page's JavaScript. The fallback is governed by `render_mode`:
  - "auto" (default): use requests; if a page comes back thin, re-fetch it with
    a headless render. Cheap when possible, robust when needed.
  - "force": render every page with the headless browser.
  - "off": never render (original lightweight behavior).
If Playwright isn't installed, "auto"/"force" degrade gracefully to requests and
the low_content flag still fires.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Literal, Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import render

USER_AGENT = "smb-pe-matcher/0.1 (+research prototype)"
REQUEST_TIMEOUT = 10  # seconds
MAX_INTERNAL_PAGES = 5
TEXT_CAP = 12_000  # total cleaned chars across all pages
LOW_CONTENT_THRESHOLD = 500  # cleaned chars below which we flag low_content
# Below this cleaned-text length a requests fetch is treated as "thin" and, in
# auto mode, retried with a headless render. Set above LOW_CONTENT_THRESHOLD so
# borderline SPA shells get a second chance before we give up on them.
THIN_TEXT_THRESHOLD = 800

RenderMode = Literal["auto", "force", "off"]

# Path fragments that signal a high-value page worth fetching.
HIGH_SIGNAL_HINTS = (
    "about",
    "service",
    "product",
    "industr",
    "solution",
    "location",
    "contact",
    "what-we-do",
    "who-we-are",
    "capabilities",
    "markets",
)


@dataclass
class IngestResult:
    """Output of ingestion handed to the extraction stage."""

    url: str
    text: str
    fetched_urls: list[str] = field(default_factory=list)
    low_content: bool = False
    # URLs for which the headless browser (not plain requests) produced the text.
    rendered_urls: list[str] = field(default_factory=list)
    # Human-readable note when rendering was requested but unavailable/failed.
    render_note: Optional[str] = None


def _normalize_url(url: str) -> str:
    """Ensure the URL has a scheme so requests can fetch it."""
    if not urlparse(url).scheme:
        return "https://" + url
    return url


def _fetch(url: str) -> str | None:
    """Fetch one URL with requests, returning HTML text or None on any error."""
    try:
        resp = requests.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype and ctype:
            return None
        return resp.text
    except requests.RequestException:
        return None


def _clean_html(html: str) -> str:
    """Strip script/style/nav/footer chrome and collapse whitespace."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "svg"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _discover_internal_links(html: str, base_url: str) -> list[str]:
    """Find up to MAX_INTERNAL_PAGES same-domain high-signal page URLs."""
    soup = BeautifulSoup(html, "html.parser")
    base_domain = urlparse(base_url).netloc
    seen: set[str] = set()
    ordered: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.netloc != base_domain:
            continue
        clean = absolute.split("#")[0].rstrip("/")
        if clean in seen or clean.rstrip("/") == base_url.rstrip("/"):
            continue
        path = parsed.path.lower()
        if any(hint in path for hint in HIGH_SIGNAL_HINTS):
            seen.add(clean)
            ordered.append(clean)
        if len(ordered) >= MAX_INTERNAL_PAGES:
            break
    return ordered


def _fetch_page(
    url: str,
    render_mode: RenderMode,
    get_renderer: Callable[[], Optional["render.HeadlessRenderer"]],
) -> tuple[str | None, bool]:
    """Fetch one page using the best available method.

    Returns (html, was_rendered). In "force" mode the headless browser is used
    directly (falling back to requests if unavailable). In "auto" mode requests
    is tried first and a headless render is attempted only when the result is
    thin — i.e. likely a client-side-rendered shell.
    """
    if render_mode == "force":
        renderer = get_renderer()
        if renderer is not None:
            rendered = renderer.fetch(url)
            if rendered is not None:
                return rendered, True
        return _fetch(url), False

    html = _fetch(url)
    if render_mode == "off":
        return html, False

    # auto: render only if requests gave us nothing or a thin shell.
    needs_render = html is None or len(_clean_html(html)) < THIN_TEXT_THRESHOLD
    if needs_render:
        renderer = get_renderer()
        if renderer is not None:
            rendered = renderer.fetch(url)
            if rendered is not None:
                # Keep whichever yielded more usable text.
                if html is None or len(_clean_html(rendered)) > len(_clean_html(html)):
                    return rendered, True
    return html, False


def _short_label(url: str) -> str:
    """A compact page label for progress lines (path, or host for the homepage)."""
    parsed = urlparse(url)
    path = parsed.path.strip("/")
    return path or parsed.netloc


def ingest(
    url: str,
    render_mode: RenderMode = "auto",
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> IngestResult:
    """Fetch homepage + a few internal pages and return cleaned, capped text.

    render_mode controls headless-browser fallback for client-side-rendered
    sites: "auto" (render thin pages only), "force" (render all), "off" (never).

    on_progress, if given, is called as (fraction, label) with fraction in 0-1
    spanning the ingest phase, so a CLI can show real per-page movement while
    pages (which may be headless-rendered, and thus slow) are fetched.
    """
    url = _normalize_url(url)
    fetched_urls: list[str] = []
    rendered_urls: list[str] = []
    chunks: list[str] = []

    def _report(fraction: float, label: str) -> None:
        if on_progress is not None:
            on_progress(fraction, label)

    # Lazily create and start the headless renderer at most once, only when a
    # page actually needs it. A note is recorded if rendering was wanted but
    # isn't available, so the caller can surface it.
    renderer_state: dict = {"renderer": None, "tried": False, "note": None}

    def get_renderer() -> Optional["render.HeadlessRenderer"]:
        if render_mode == "off":
            return None
        if not renderer_state["tried"]:
            renderer_state["tried"] = True
            if not render.is_available():
                renderer_state["note"] = (
                    "Headless rendering requested but Playwright is not installed; "
                    "fell back to plain fetch. Install requirements-render.txt and "
                    "run `playwright install chromium` to handle JS-heavy sites."
                )
            else:
                instance = render.HeadlessRenderer()
                try:
                    instance.start()
                    renderer_state["renderer"] = instance
                except RuntimeError as exc:
                    renderer_state["note"] = str(exc)
        return renderer_state["renderer"]

    try:
        _report(0.0, "Fetching homepage…")
        home_html, home_rendered = _fetch_page(url, render_mode, get_renderer)
        if home_html is None:
            # Homepage unreachable: return an empty, low-content result so the
            # pipeline can still record the run rather than crashing.
            _report(1.0, "Homepage unreachable")
            return IngestResult(
                url=url,
                text="",
                fetched_urls=[],
                low_content=True,
                render_note=renderer_state["note"],
            )

        fetched_urls.append(url)
        if home_rendered:
            rendered_urls.append(url)
        chunks.append(_clean_html(home_html))

        links = _discover_internal_links(home_html, url)
        total_pages = 1 + len(links)
        _report(
            1 / total_pages,
            f"Homepage{' (rendered)' if home_rendered else ''} · {len(links)} more page(s)",
        )

        for index, link in enumerate(links):
            # Report before fetching so the slow render shows the right label.
            _report((1 + index) / total_pages, f"Fetching {_short_label(link)}…")
            page_html, page_rendered = _fetch_page(link, render_mode, get_renderer)
            if page_html is None:
                continue
            fetched_urls.append(link)
            if page_rendered:
                rendered_urls.append(link)
            chunks.append(_clean_html(page_html))

        _report(1.0, "Ingest complete")
    finally:
        if renderer_state["renderer"] is not None:
            renderer_state["renderer"].stop()

    combined = "\n\n".join(c for c in chunks if c).strip()
    if len(combined) > TEXT_CAP:
        combined = combined[:TEXT_CAP]

    low_content = len(combined) < LOW_CONTENT_THRESHOLD
    return IngestResult(
        url=url,
        text=combined,
        fetched_urls=fetched_urls,
        low_content=low_content,
        rendered_urls=rendered_urls,
        render_note=renderer_state["note"],
    )
