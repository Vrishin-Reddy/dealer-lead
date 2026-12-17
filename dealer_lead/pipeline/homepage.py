"""Stage 1 -> 2: Discover and open the New Vehicle Inventory page from a dealership homepage."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Page

from dealer_lead.browser import (
    dismiss_overlays,
    goto_and_settle,
    same_site_domain,
    wait_for_settle,
)
from dealer_lead.pipeline.inventory import wait_for_inventory_listings

EXCLUDED_DOMAINS = (
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "linkedin.com",
    "tiktok.com",
    "google.com",
    "maps.google.com",
    "apple.com",
    "carfax.com",
    "kbb.com",
    "edmunds.com",
)

POSITIVE_TEXT_RULES: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"\b(all\s+new\s+(vehicles?|inventory|cars?)|view\s+all\s+new)\b", re.I), 140),
    (re.compile(r"\b(new\s+inventory|new\s+vehicles?|new\s+cars?)\b", re.I), 125),
    (re.compile(r"\b(shop\s+new|search\s+new|browse\s+new|view\s+new)\b", re.I), 110),
    (re.compile(r"^\s*new\s*$", re.I), 70),
    (re.compile(r"\bnew\b", re.I), 25),
]

POSITIVE_URL_RULES: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"/(new-inventory|new-vehicles|new_inventory|new_vehicles)(/|\.htm|\.html|/index\.htm)?(\?|$)", re.I), 120),
    (re.compile(r"/searchnew\.aspx", re.I), 120),
    (re.compile(r"[?&](search|condition|type|status)=new(&|$)", re.I), 110),
    (re.compile(r"/inventory/new(/|\?|$)", re.I), 110),
    (re.compile(r"/new-cars(/|\?|$)", re.I), 100),
    (re.compile(r"/(new-inventory|new-vehicles|vehicles/new)", re.I), 90),
    (re.compile(r"/new/", re.I), 40),
]

NEGATIVE_TEXT_OR_URL = re.compile(
    r"(used|pre-?owned|certified|cpo|specials?|offers?|incentives?|lease|financ|credit|"
    r"service|parts|collision|body\s*shop|tires?|trade-?in|sell\s*(us|your)|apprais|"
    r"career|jobs|about|contact|hours|directions|map|blog|news|reviews?|compare|"
    r"saved|favorites?|wishlist|custom\s*order|build\s*(and|&)\s*price|recall|warranty|"
    r"fleet|commercial|accessories|privacy|terms)",
    re.I,
)

COMMON_INVENTORY_PATHS = [
    "/new-inventory/index.htm",
    "/new-inventory/",
    "/new-vehicles/",
    "/searchnew.aspx",
    "/VehicleSearchResults?search=new",
    "/inventory/new/",
    "/new-cars/",
]


@dataclass
class LinkCandidate:
    href: str
    text: str
    aria_label: str
    visible: bool
    in_nav: bool
    score: int


def _score_link(base_url: str, href: str, text: str, aria_label: str, visible: bool, in_nav: bool) -> int:
    if not href:
        return -1000
    lower_href = href.strip().lower()
    if lower_href.startswith(("javascript:", "mailto:", "tel:", "#")):
        return -1000

    abs_url = urljoin(base_url, href.strip())
    parsed = urlparse(abs_url)
    if parsed.scheme not in ("http", "https"):
        return -1000

    host = (parsed.hostname or "").lower()
    if any(dom in host for dom in EXCLUDED_DOMAINS):
        return -1000

    # Strip fragment-only self links
    if parsed.path in ("", "/") and not parsed.query and parsed.fragment:
        return -1000

    combined_text = f"{text} {aria_label}".strip()
    path_and_query = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path

    score = 0
    for pattern, pts in POSITIVE_TEXT_RULES:
        if pattern.search(combined_text):
            score += pts
            break

    for pattern, pts in POSITIVE_URL_RULES:
        if pattern.search(path_and_query):
            score += pts
            break

    if in_nav:
        score += 30
    if visible:
        score += 20

    # Same-site preference
    if same_site_domain(base_url, abs_url):
        score += 35
    else:
        # Cross-domain links (like external OEM or sister site) are penalized unless very explicit
        score -= 60

    # Strong negative signals
    if NEGATIVE_TEXT_OR_URL.search(combined_text):
        score -= 180
    if NEGATIVE_TEXT_OR_URL.search(path_and_query):
        score -= 150

    # Slight penalty for overly long marketing sentences
    if len(combined_text) > 70:
        score -= 40

    # Slight penalty if URL looks like an already-specific single vehicle VDP rather than SRP
    if re.search(r"/[A-HJ-NPR-Z0-9]{17}", abs_url):
        score -= 90

    return score


def collect_inventory_candidates(page: Page) -> list[LinkCandidate]:
    """Extract and score all anchor links on the page for New Vehicle Inventory likelihood."""
    base_url = page.url
    raw_links = page.evaluate(
        """() => {
            const results = [];
            for (const a of document.querySelectorAll('a[href]')) {
                const href = a.getAttribute('href') || '';
                const text = (a.innerText || a.textContent || '').replace(/\\s+/g, ' ').trim();
                const aria = (a.getAttribute('aria-label') || a.getAttribute('title') || '').trim();
                const rect = a.getBoundingClientRect();
                const style = window.getComputedStyle(a);
                const visible = rect.width > 0 && rect.height > 0 &&
                    style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
                const inNav = Boolean(a.closest('header, nav, [role="navigation"], .navbar, .menu, #menu, #nav'));
                results.push({ href, text, aria, visible, inNav });
            }
            return results;
        }"""
    )

    best_by_url: dict[str, LinkCandidate] = {}
    for item in raw_links or []:
        abs_url = urljoin(base_url, item["href"].strip())
        score = _score_link(
            base_url=base_url,
            href=item["href"],
            text=item["text"],
            aria_label=item["aria"],
            visible=bool(item["visible"]),
            in_nav=bool(item["inNav"]),
        )
        if score <= 0:
            continue
        candidate = LinkCandidate(
            href=abs_url,
            text=item["text"],
            aria_label=item["aria"],
            visible=bool(item["visible"]),
            in_nav=bool(item["inNav"]),
            score=score,
        )
        existing = best_by_url.get(abs_url)
        if existing is None or candidate.score > existing.score:
            best_by_url[abs_url] = candidate

    return sorted(best_by_url.values(), key=lambda c: c.score, reverse=True)


def _expand_nav_dropdowns(page: Page) -> None:
    """Hover or click top-level 'New' / 'Inventory' nav triggers to reveal dropdown links."""
    triggers = page.evaluate(
        """() => {
            const matches = [];
            const els = document.querySelectorAll('header a, header button, nav a, nav button, [role="navigation"] a, [role="navigation"] button');
            for (let i = 0; i < els.length; i++) {
                const el = els[i];
                const txt = (el.innerText || '').replace(/\\s+/g, ' ').replace(/[^a-zA-Z0-9\\s]/g, '').trim();
                if (/^(new|new\\s*vehicles?|new\\s*inventory|inventory|vehicles?|shop)$/i.test(txt)) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width > 0 && rect.height > 0) {
                        matches.push({ x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, text: txt, href: el.getAttribute('href') || '' });
                    }
                }
            }
            return matches.slice(0, 4);
        }"""
    )
    for t in triggers or []:
        try:
            page.mouse.move(t["x"], t["y"])
            page.wait_for_timeout(250)
            # If it's a button or #/javascript link, click to open menu
            href = (t.get("href") or "").strip().lower()
            if not href or href.startswith(("#", "javascript:")):
                page.mouse.click(t["x"], t["y"])
                page.wait_for_timeout(300)
        except Exception:
            continue


def looks_like_inventory_page(page: Page) -> tuple[bool, str]:
    """Verify the current page looks like a dealership vehicle inventory/search listing page."""
    try:
        info = page.evaluate(
            """() => {
                const url = location.href;
                const title = document.title || '';
                const text = (document.body ? document.body.innerText : '') || '';
                const lower = text.toLowerCase();
                if (/\\b404\\b|page not found|cannot be found/i.test(title) || /page not found/i.test(lower.slice(0, 800))) {
                    return { is404: true };
                }
                const yearMatches = (text.match(/\\b202[0-8]\\b/g) || []).length;
                const priceMatches = (text.match(/\\$[1-9][0-9]{1,2},[0-9]{3}/g) || []).length;
                const vinMatches = (text.match(/\\b[A-HJ-NPR-Z0-9]{17}\\b/g) || []).length;
                const detailsMatches = (text.match(/view details|see details|check availability|get e-?price|vehicle details/gi) || []).length;
                const availMatches = (text.match(/\\b\\d+\\s+available\\b|results:\\s*\\d+\\s+vehicles?|search by year,? make/gi) || []).length;
                const invLinks = document.querySelectorAll('a[href*="/inventory/new"], a[href*="/new-inventory"], a[href*="/new-vehicles"]').length;
                const linkCount = document.querySelectorAll('a[href]').length;
                return {
                    is404: false,
                    url,
                    title,
                    yearMatches,
                    priceMatches,
                    vinMatches,
                    detailsMatches,
                    availMatches,
                    invLinks,
                    linkCount,
                };
            }"""
        )
    except Exception as exc:
        return False, f"evaluation error: {exc}"

    if not info or info.get("is404"):
        return False, "404 / page not found"

    url = info.get("url", "")
    years = info.get("yearMatches", 0)
    prices = info.get("priceMatches", 0)
    vins = info.get("vinMatches", 0)
    details = info.get("detailsMatches", 0)
    avail = info.get("availMatches", 0)
    inv_links = info.get("invLinks", 0)

    url_signal = bool(
        re.search(
            r"(new-inventory|new-vehicles|searchnew|vehiclesearchresults|inventory|new-cars|/new/)",
            url,
            re.I,
        )
    )
    content_score = (
        (1 if years >= 3 else 0)
        + (1 if prices >= 2 else 0)
        + (1 if vins >= 1 else 0)
        + (1 if details >= 2 else 0)
        + (1 if (avail >= 2 or (avail >= 1 and inv_links >= 4)) else 0)
    )

    if content_score >= 2 or (url_signal and content_score >= 1):
        return True, f"years={years}, prices={prices}, vins={vins}, details={details}, avail={avail}"
    return False, f"weak inventory signals (years={years}, prices={prices}, vins={vins}, details={details}, avail={avail})"


def navigate_to_new_inventory(page: Page, timeout_ms: int = 25000) -> tuple[bool, str, dict]:
    """From an already-loaded homepage, find and open the New Vehicle Inventory page."""
    homepage_url = page.url

    # Check if homepage URL already is an inventory SRP (rare, e.g. user passed SRP directly)
    already_inv, reason = looks_like_inventory_page(page)
    if already_inv and re.search(r"(new-inventory|new-vehicles|searchnew|search=new|condition=new)", homepage_url, re.I):
        return True, f"Already on new inventory page ({reason})", {"candidates_tried": 0}

    candidates = collect_inventory_candidates(page)

    # If no high-confidence candidate found, expand dropdowns and rescan
    if not candidates or candidates[0].score < 120:
        _expand_nav_dropdowns(page)
        expanded_candidates = collect_inventory_candidates(page)
        if expanded_candidates and (not candidates or expanded_candidates[0].score > candidates[0].score):
            candidates = expanded_candidates

    tried: list[dict] = []
    # Try top candidates
    for cand in candidates[:5]:
        tried.append({"url": cand.href, "text": cand.text, "score": cand.score})
        if not goto_and_settle(page, cand.href, timeout_ms=timeout_ms):
            continue
        dismiss_overlays(page)
        wait_for_settle(page, max_wait_ms=2500)
        wait_for_inventory_listings(page, max_wait_ms=5500)
        ok, inv_detail = looks_like_inventory_page(page)
        if ok:
            return True, f"Opened '{cand.text or cand.href}' (score={cand.score}; {inv_detail})", {
                "selected": {"url": cand.href, "text": cand.text, "score": cand.score},
                "tried": tried,
            }

    # Last-resort fallback: probe common standard dealership inventory paths on same origin
    parsed_home = urlparse(homepage_url)
    origin = f"{parsed_home.scheme}://{parsed_home.netloc}"
    for path in COMMON_INVENTORY_PATHS:
        probe_url = urljoin(origin, path)
        if any(t["url"] == probe_url for t in tried):
            continue
        tried.append({"url": probe_url, "text": "<common_path_probe>", "score": 0})
        if not goto_and_settle(page, probe_url, timeout_ms=min(timeout_ms, 15000)):
            continue
        dismiss_overlays(page)
        wait_for_inventory_listings(page, max_wait_ms=5000)
        ok, inv_detail = looks_like_inventory_page(page)
        if ok:
            return True, f"Opened common path {probe_url} ({inv_detail})", {
                "selected": {"url": probe_url, "text": "<common_path_probe>", "score": 0},
                "tried": tried,
            }

    # Restore homepage if needed? Not strictly necessary, return failure
    return False, f"Could not find valid new inventory page (tried {len(tried)} URLs)", {"tried": tried}
