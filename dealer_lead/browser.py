"""Browser lifecycle, navigation, anti-bot checks, and overlay dismissal helpers."""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Iterator
from urllib.parse import urlparse

from playwright.sync_api import Browser, BrowserContext, Frame, Page, Playwright, sync_playwright

from dealer_lead.models import RunConfig

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/135.0.0.0 Safari/537.36"
)

STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
window.chrome = window.chrome || { runtime: {} };
"""

BOT_BLOCK_PATTERNS = [
    re.compile(r"attention required!\s*\|\s*cloudflare", re.I),
    re.compile(r"just a moment\.\.\.", re.I),
    re.compile(r"checking your browser before accessing", re.I),
    re.compile(r"access denied\s*[-–|]?\s*you don't have permission", re.I),
    re.compile(r"pardon our interruption", re.I),
    re.compile(r"verify you are human", re.I),
    re.compile(r"enable javascript and cookies to continue", re.I),
]

OVERLAY_DISMISS_SELECTORS = [
    # OneTrust / CookieBot / Termly / ComplyAuto / generic cookie banners
    "#onetrust-accept-btn-handler",
    "button#accept-recommended-btn-handler",
    "button.t-acceptAllButton",
    "button[id*='cookie' i][id*='accept' i]",
    "button[class*='cookie' i][class*='accept' i]",
    "button[aria-label*='accept' i][aria-label*='cookie' i]",
    "button[aria-label='Close' i]",
    "button[aria-label='Close dialog' i]",
    "button[aria-label='Close modal' i]",
    "button[aria-label='Dismiss' i]",
    ".modal.show button.close",
    ".modal.show .btn-close",
    "[role='dialog'] button[aria-label*='close' i]",
    "[role='dialog'] button.close",
    "[role='dialog'] .btn-close",
]

OVERLAY_ACCEPT_TEXT_RE = re.compile(
    r"^(accept|accept all|accept all cookies|accept cookies|allow all cookies|i accept|agree|"
    r"got it|ok, got it|continue to site|no thanks|no, thanks|maybe later|close|dismiss)$",
    re.I,
)


def normalize_url(url: str) -> str:
    """Ensure URL has a scheme and clean whitespace."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty")
    parsed = urlparse(cleaned)
    if not parsed.scheme:
        cleaned = f"https://{cleaned}"
    return cleaned


def same_site_domain(url_a: str, url_b: str) -> bool:
    """Return True if two URLs share the same registrable host (ignoring www.)."""
    host_a = (urlparse(url_a).hostname or "").lower().removeprefix("www.")
    host_b = (urlparse(url_b).hostname or "").lower().removeprefix("www.")
    if not host_a or not host_b:
        return False
    return host_a == host_b or host_a.endswith(f".{host_b}") or host_b.endswith(f".{host_a}")


@contextmanager
def launch_browser_session(config: RunConfig) -> Iterator[tuple[Playwright, Browser, BrowserContext, Page]]:
    """Context manager yielding a configured Playwright page."""
    pw = sync_playwright().start()
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-dev-shm-usage",
    ]
    if config.headless:
        launch_args.append("--headless=new")

    browser: Browser | None = None
    last_exc: Exception | None = None
    for channel in ("chrome", "msedge", None):
        try:
            kwargs: dict = {
                "headless": config.headless,
                "slow_mo": config.slow_mo_ms,
                "args": launch_args,
            }
            if channel:
                kwargs["channel"] = channel
            browser = pw.chromium.launch(**kwargs)
            break
        except Exception as exc:
            last_exc = exc
            continue
    if browser is None:
        pw.stop()
        raise RuntimeError(f"Failed to launch Chromium/Chrome browser: {last_exc}")
    context = browser.new_context(
        viewport={"width": 1440, "height": 900},
        user_agent=DEFAULT_USER_AGENT,
        locale="en-US",
        timezone_id="America/Chicago",
        ignore_https_errors=True,
    )
    context.add_init_script(STEALTH_INIT_SCRIPT)
    page = context.new_page()
    page.set_default_timeout(config.step_timeout_ms)
    try:
        yield pw, browser, context, page
    finally:
        try:
            context.close()
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass


def goto_and_settle(page: Page, url: str, timeout_ms: int = 25000) -> bool:
    """Navigate to url and wait for DOM + brief hydration without hanging on analytics."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    except Exception:
        return False
    wait_for_settle(page, max_wait_ms=4500)
    return True


def wait_for_settle(page: Page, max_wait_ms: int = 3500) -> None:
    """Wait briefly for load event and JS rendering, tolerating long-polling trackers."""
    try:
        page.wait_for_load_state("load", timeout=min(max_wait_ms, 3000))
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=min(max_wait_ms, 2000))
    except Exception:
        pass
    page.wait_for_timeout(450)


def detect_bot_block(page: Page) -> str | None:
    """Detect if the current page is an anti-bot challenge or block page."""
    try:
        title = page.title() or ""
        body_text = page.evaluate(
            "() => (document.body && document.body.innerText ? document.body.innerText.slice(0, 2000) : '')"
        )
    except Exception:
        return None
    combined = f"{title}\n{body_text}"
    for pattern in BOT_BLOCK_PATTERNS:
        if pattern.search(combined):
            return pattern.pattern
    return None


def dismiss_overlays(page: Page) -> int:
    """Best-effort dismissal of cookie banners and blocking popups. Returns count dismissed."""
    dismissed = 0
    for selector in OVERLAY_DISMISS_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0 and locator.is_visible(timeout=250):
                locator.click(timeout=1000)
                dismissed += 1
                page.wait_for_timeout(200)
        except Exception:
            continue

    # Check small floating buttons matching cookie/promo dismissal text
    try:
        clicked = page.evaluate(
            """(patternSrc) => {
                const re = new RegExp(patternSrc, 'i');
                let count = 0;
                const candidates = document.querySelectorAll('button, [role="button"], a.btn, a.button');
                for (const el of candidates) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) continue;
                    const style = window.getComputedStyle(el);
                    if (style.visibility === 'hidden' || style.display === 'none') continue;
                    const text = (el.innerText || el.getAttribute('aria-label') || '').trim();
                    if (!text || text.length > 30) continue;
                    if (!re.test(text)) continue;
                    // Only click if inside a likely banner/dialog/overlay
                    const inOverlay = el.closest('[role="dialog"], [class*="cookie" i], [id*="cookie" i], [class*="consent" i], [class*="termly" i], [class*="comply" i], [class*="modal" i], [class*="popup" i], [class*="banner" i], [class*="privacy" i]');
                    if (inOverlay) {
                        el.click();
                        count++;
                        if (count >= 4) break;
                    }
                }
                // Close promotional / reward / sign-in popups that block the page
                const dialogs = document.querySelectorAll('[role="dialog"], [aria-modal="true"], [class*="modal" i], [class*="popup" i], [class*="overlay" i]');
                for (const dlg of dialogs) {
                    const st = window.getComputedStyle(dlg);
                    const r = dlg.getBoundingClientRect();
                    if (st.display === 'none' || st.visibility === 'hidden' || r.width < 150 || r.height < 100) continue;
                    const dTxt = (dlg.innerText || '').toLowerCase();
                    if (/reward card|reward code|gift card|sweepstakes|spin to win|sign in for the best experience|subscribe to our newsletter/.test(dTxt)) {
                        const closeBtn = dlg.querySelector('button[aria-label*="close" i], button.close, .btn-close, [class*="close" i], a[aria-label*="close" i]');
                        if (closeBtn) {
                            closeBtn.click();
                            count++;
                        }
                    }
                }
                return count;
            }""",
            OVERLAY_ACCEPT_TEXT_RE.pattern,
        )
        dismissed += int(clicked or 0)
    except Exception:
        pass

    return dismissed


def iter_accessible_frames(page: Page) -> list[Frame]:
    """Return main frame followed by all attached child frames."""
    frames: list[Frame] = []
    for frame in page.frames:
        if not frame.is_detached():
            frames.append(frame)
    return frames
