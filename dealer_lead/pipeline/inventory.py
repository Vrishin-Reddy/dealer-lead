"""Stage 2 -> 3: Pick a vehicle from the New Inventory SRP and open its Vehicle Details Page (VDP)."""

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

VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")
YEAR_RE = re.compile(r"\b202[0-8]\b")

NEGATIVE_VDP_TEXT = re.compile(
    r"(carfax|autocheck|window\s*sticker|monroney|trade|financ|payment|calculat|credit|"
    r"compare|save|favorite|bookmark|share|print|directions|call\s*us|text\s*us|chat|"
    r"page\s*\d+|next|previous|prev|last|first|sort|filter|reset|clear|"
    r"get\s*e-?price|check\s*availability|confirm\s*availability|schedule\s*test|apply\s*now|"
    r"used|pre-?owned|certified|cpo|incentives?|specials?|lease\s*offer)",
    re.I,
)

NEGATIVE_VDP_URL = re.compile(
    r"(carfax\.com|autocheck|windowsticker|monroney|trade|financ|payment-?calculat|calculat|"
    r"used-inventory|used-vehicles|pre-owned|certified|specials|incentives|service|parts|"
    r"\?(page|pg|sort|order)=)",
    re.I,
)

POSITIVE_VDP_URL = [
    (re.compile(r"[A-HJ-NPR-Z0-9]{17}", re.I), 130),
    (re.compile(r"/VehicleDetails/", re.I), 125),
    (re.compile(r"/(inventory|vehicles?)/new-[a-z0-9-]+", re.I), 115),
    (re.compile(r"/new/[^/]+/20[0-9]{2}-", re.I), 120),
    (re.compile(r"/(vdp|vehicle-details|vehicle|details)/", re.I), 90),
    (re.compile(r"-for-sale-", re.I), 85),
    (re.compile(r"/202[0-8]-[a-z0-9-]+", re.I), 75),
]


@dataclass
class VDPCandidate:
    href: str
    text: str
    card_title: str
    score: int
    is_model_hub: bool = False


def wait_for_inventory_listings(page: Page, max_wait_ms: int = 7000) -> None:
    """Wait for dynamic SRP vehicle cards to render."""
    deadline_step = 500
    elapsed = 0
    while elapsed < max_wait_ms:
        try:
            ready = page.evaluate(
                """() => {
                    const text = (document.body ? document.body.innerText : '') || '';
                    const years = (text.match(/\\b202[0-8]\\b/g) || []).length;
                    const prices = (text.match(/\\$[1-9][0-9]{1,2},[0-9]{3}/g) || []).length;
                    const vins = (text.match(/\\b[A-HJ-NPR-Z0-9]{17}\\b/g) || []).length;
                    return (years >= 2 && (prices >= 1 || vins >= 1)) || vins >= 2;
                }"""
            )
            if ready:
                return
        except Exception:
            pass
        page.wait_for_timeout(deadline_step)
        elapsed += deadline_step


def collect_vdp_candidates(page: Page) -> list[VDPCandidate]:
    """Scan the inventory SRP for links pointing to individual Vehicle Details Pages."""
    current_url = page.url
    raw = page.evaluate(
        """() => {
            const items = [];
            const links = document.querySelectorAll('a[href]');
            for (const a of links) {
                const href = a.getAttribute('href') || '';
                const text = (a.innerText || a.textContent || '').replace(/\\s+/g, ' ').trim();
                const aria = (a.getAttribute('aria-label') || a.getAttribute('title') || '').trim();
                const rect = a.getBoundingClientRect();
                const style = window.getComputedStyle(a);
                const visible = rect.width > 0 && rect.height > 0 &&
                    style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
                if (!visible) continue;
                const inHeaderOrFooter = Boolean(a.closest('header, footer, nav, [role="navigation"]'));
                if (inHeaderOrFooter) continue;

                const card = a.closest(
                    '[data-vin], [data-vehicle-id], article, li, [class*="vehicle" i], ' +
                    '[class*="inventory" i], [class*="listing" i], [class*="card" i], [class*="result" i]'
                );
                let cardText = '';
                let cardHeading = '';
                if (card) {
                    cardText = (card.innerText || '').replace(/\\s+/g, ' ').slice(0, 600);
                    const h = card.querySelector('h1, h2, h3, h4, [class*="title" i], [class*="name" i]');
                    if (h) cardHeading = (h.innerText || '').replace(/\\s+/g, ' ').trim();
                }
                items.push({ href, text, aria, cardText, cardHeading, hasCard: Boolean(card) });
            }
            return items;
        }"""
    )

    best_by_url: dict[str, VDPCandidate] = {}
    for item in raw or []:
        href = (item.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        abs_url = urljoin(current_url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if abs_url.rstrip("/") == current_url.rstrip("/"):
            continue
        if not same_site_domain(current_url, abs_url):
            continue

        text = item.get("text") or ""
        aria = item.get("aria") or ""
        combined = f"{text} {aria}".strip()
        card_text = item.get("cardText") or ""
        card_heading = item.get("cardHeading") or ""
        path_query = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path

        if NEGATIVE_VDP_URL.search(abs_url):
            continue
        if NEGATIVE_VDP_TEXT.search(combined):
            continue
        # If the card itself is explicitly labeled Used / Pre-Owned (and not New), skip
        if re.search(r"\b(used|pre-?owned|certified)\b", card_heading, re.I) and not re.search(r"\bnew\b", card_heading, re.I):
            continue

        score = 0
        for pat, pts in POSITIVE_VDP_URL:
            if pat.search(path_query):
                score += pts

        if YEAR_RE.search(combined):
            score += 75
        if re.search(r"\b(view|see|vehicle|more)\s*(details?|info|vehicle)\b", combined, re.I):
            score += 65
        if re.search(r"\bnew\b", combined, re.I) or re.search(r"/new", path_query, re.I):
            score += 20

        has_card = bool(item.get("hasCard"))
        has_price_in_card = bool(re.search(r"\$[1-9][0-9]{1,2},[0-9]{3}", card_text))
        has_vin_in_card = bool(VIN_RE.search(card_text))
        has_stock_in_card = bool(re.search(r"\bstock\s*#?[:\s]*[A-Z0-9-]+", card_text, re.I))

        if has_card:
            score += 20
        if has_price_in_card:
            score += 35
        if has_vin_in_card:
            score += 45
        if has_stock_in_card:
            score += 25

        # Detect model-showcase / model-filter link (e.g. "View Camry Inventory", "View All 12 Available", "71 Available Toyota RAV4")
        is_model_hub = bool(
            re.search(r"(view|shop)\s+.*inventory|all\s+\d+\s+available|view\s+all|\b\d+\s+available\b", combined, re.I)
            or (not has_vin_in_card and re.search(r"[?&]model=|/inventory/new/[^/]+/[^/?]+", path_query, re.I))
        )
        if is_model_hub and not has_vin_in_card:
            # Give enough score to act as an intermediate hop when no direct VDPs exist,
            # while still ranking below real VIN/VDP links.
            score = max(score, 65)
            if has_price_in_card:
                score += 10
            if YEAR_RE.search(card_heading):
                score += 10

        # Prefer links that have text or clear aria rather than empty image links unless image links point to VDP URL
        if not combined and score < 80:
            continue

        if score < 55:
            continue

        title_guess = card_heading or text or aria
        cand = VDPCandidate(
            href=abs_url,
            text=text or aria,
            card_title=title_guess[:120],
            score=score,
            is_model_hub=is_model_hub,
        )
        existing = best_by_url.get(abs_url)
        if existing is None or cand.score > existing.score:
            best_by_url[abs_url] = cand

    return sorted(best_by_url.values(), key=lambda c: c.score, reverse=True)


def looks_like_vdp_page(page: Page, prev_url: str) -> tuple[bool, str, str | None]:
    """Check whether the current page looks like a single-vehicle Vehicle Details Page."""
    try:
        info = page.evaluate(
            """() => {
                const url = location.href;
                const title = document.title || '';
                const h1El = document.querySelector('h1');
                const h1 = h1El ? (h1El.innerText || '').replace(/\\s+/g, ' ').trim() : '';
                const text = (document.body ? document.body.innerText : '') || '';
                const lower = text.toLowerCase();
                if (/\\b404\\b|page not found|vehicle (is )?no longer available|sold out/i.test(title + ' ' + h1)) {
                    return { invalid: true, reason: '404 or sold' };
                }
                const vins = text.match(/\\b[A-HJ-NPR-Z0-9]{17}\\b/g) || [];
                const uniqueVins = new Set(vins).size;
                const hasYearInH1 = /\\b202[0-8]\\b/.test(h1) || /\\b202[0-8]\\b/.test(title);
                const hasPrice = /\\$[1-9][0-9]{1,2},[0-9]{3}/.test(text);
                const hasFormOrCta = Boolean(
                    document.querySelector('form input[type="email"], form input[name*="email" i], form input[name*="phone" i], input[placeholder*="email" i]') ||
                    document.querySelector('iframe[src]') ||
                    /(check availability|confirm availability|get (today'?s |best |out-the-door |e-?)?pric|get (more )?info|request (more )?info|inquire|schedule test drive|get quote|unlock pric|i'?m interested)/i.test(text)
                );
                const hasSpecs = /(vin|stock|exterior|interior|transmission|drivetrain|engine|mileage|mpg)/i.test(lower);
                return {
                    invalid: false,
                    url,
                    title,
                    h1,
                    uniqueVins,
                    hasYearInH1,
                    hasPrice,
                    hasFormOrCta,
                    hasSpecs,
                };
            }"""
        )
    except Exception as exc:
        return False, f"evaluation error: {exc}", None

    if not info or info.get("invalid"):
        return False, (info or {}).get("reason", "invalid page"), None

    url = info.get("url", "")
    url_changed = url.rstrip("/") != prev_url.rstrip("/")
    unique_vins = info.get("uniqueVins", 0)
    has_year_h1 = bool(info.get("hasYearInH1"))
    has_specs = bool(info.get("hasSpecs"))
    has_form_or_cta = bool(info.get("hasFormOrCta"))
    vdp_url_hit = any(pat.search(url) for pat, _ in POSITIVE_VDP_URL)

    # Note: SRPs often show 10-25 unique VINs in cards, whereas a VDP typically shows 1-4 VINs (main vehicle + maybe similar vehicles)
    looks_like_multi_srp = unique_vins >= 6 and not vdp_url_hit and not has_year_h1

    vehicle_title = info.get("h1") or info.get("title") or None

    has_single_vin = 1 <= unique_vins <= 4
    if url_changed and not looks_like_multi_srp and has_form_or_cta and (vdp_url_hit or has_year_h1 or has_single_vin):
        return True, f"vdp_url={vdp_url_hit}, year_h1={has_year_h1}, vins={unique_vins}, specs={has_specs}", vehicle_title

    return False, f"not VDP (url_changed={url_changed}, vdp_url={vdp_url_hit}, year_h1={has_year_h1}, vins={unique_vins})", vehicle_title


def open_vehicle_details_page(
    page: Page,
    timeout_ms: int = 25000,
    max_attempts: int = 4,
    _depth: int = 0,
) -> tuple[bool, str, str | None, dict]:
    """From an inventory SRP, select a new vehicle and navigate to its VDP."""
    srp_url = page.url
    wait_for_inventory_listings(page)
    candidates = collect_vdp_candidates(page)

    if not candidates:
        return False, "No candidate vehicle links found on inventory page", None, {"candidates": 0}

    tried: list[dict] = []
    for cand in candidates[:max_attempts]:
        tried.append({"url": cand.href, "title": cand.card_title, "score": cand.score})
        if not goto_and_settle(page, cand.href, timeout_ms=timeout_ms):
            continue
        dismiss_overlays(page)
        wait_for_settle(page, max_wait_ms=3000)

        ok, detail, title = looks_like_vdp_page(page, srp_url)
        if ok:
            return True, f"Opened VDP '{title or cand.card_title}' ({detail})", title or cand.card_title, {
                "selected": {"url": page.url, "score": cand.score},
                "tried": tried,
            }

        # If we landed on a model-specific SRP (intermediate hub), recurse once to pick a vehicle
        if _depth == 0:
            wait_for_inventory_listings(page, max_wait_ms=3500)
            sub_candidates = collect_vdp_candidates(page)
            if sub_candidates and sub_candidates[0].score >= 90:
                sub_ok, sub_detail, sub_title, sub_meta = open_vehicle_details_page(
                    page, timeout_ms=timeout_ms, max_attempts=max_attempts, _depth=1
                )
                if sub_ok:
                    return True, f"Via model listing -> {sub_detail}", sub_title, {
                        "intermediate_url": page.url,
                        "sub": sub_meta,
                        "tried": tried,
                    }

    return False, f"Tried {len(tried)} vehicle links but none resolved to a valid VDP", None, {"tried": tried}
