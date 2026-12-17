"""Stage 3 -> 4: Locate, fill, and submit the vehicle inquiry form on a VDP and verify confirmation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from playwright.sync_api import Frame, Page, Response

from dealer_lead.browser import dismiss_overlays, iter_accessible_frames, wait_for_settle
from dealer_lead.models import ContactInfo, FailureReason, SubmissionStatus

CTA_PRIORITY_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"\b(check|confirm)\s+availability\b", re.I), 150),
    (re.compile(r"\b(get|unlock|request)\s+.{0,25}(e-?price|internet\s+price|best\s+price|out-the-door\s+price|pricing|price|quote)\b", re.I), 140),
    (re.compile(r"\b(i'?m|i\s+am)\s+interested\b", re.I), 135),
    (re.compile(r"\b((get|request)\s+(more\s+)?info(rmation)?|inquire(\s+now)?|ask\s+(a\s+)?question|more\s+info)\b", re.I), 130),
    (re.compile(r"\b(contact\s+(us|dealer)|email\s+us|message\s+us|send\s+(a\s+)?message)\b", re.I), 115),
    (re.compile(r"\bschedule\s+(a\s+)?test\s+drive\b", re.I), 100),
    (re.compile(r"\bget\s+started\b", re.I), 60),
]

CTA_NEGATIVE_PATTERN = re.compile(
    r"(chat|live\s*chat|text\s*us|sms|trade|apprais|financ|credit|pre-?qualif|"
    r"payment|calculat|buy\s+online|checkout|reserve|carfax|window\s*sticker|"
    r"share|print|save|favorite|compare|directions|call\s)",
    re.I,
)

CONFIRMATION_PATTERNS = [
    re.compile(r"\bthank\s+you\s+(for|test\s+lead)\b", re.I),
    re.compile(r"\bthank\s+you[!.,]?\s*(we('ve|\s+have)?\s+received|your\s+(request|inquiry|message|e-?price|quote)|a\s+(representative|specialist)|someone\s+will)\b", re.I),
    re.compile(r"\bthanks\s+for\s+(your|contacting|reaching|inquiring|submitting)", re.I),
    re.compile(r"\bwe('ve|\s+have)?\s+received\s+your\b", re.I),
    re.compile(r"\b(inquiry|request|message|submission|form)\s+(has\s+been\s+)?(sent|submitted|received|confirmed)\b", re.I),
    re.compile(r"\bsomeone\s+(from\s+our\s+team\s+)?will\s+(contact|reach\s+out|be\s+in\s+touch)\b", re.I),
    re.compile(r"\ba\s+(representative|specialist|team\s+member)\s+will\s+(contact|reach\s+out)\b", re.I),
    re.compile(r"\bwe('ll|\s+will)\s+(be\s+in\s+touch|contact\s+you|get\s+back\s+to\s+you)\b", re.I),
    re.compile(r"\byour\s+(e-?price|quote|request)\s+(quote\s+)?is\s+(on\s+its\s+way|ready)\b", re.I),
]

ERROR_TEXT_PATTERNS = [
    re.compile(r"\b(please\s+enter\s+a\s+(valid|phone\s+number)|this\s+field\s+is\s+required|is\s+required)\b", re.I),
    re.compile(r"\b(invalid\s+(email|phone|zip)|please\s+complete\s+the\s+captcha|captcha\s+(failed|required))\b", re.I),
    re.compile(r"\b(something\s+went\s+wrong|unable\s+to\s+(submit|process\s+your\s+request)|submission\s+failed|error\s+submitting|please\s+try\s+again\s+later)\b", re.I),
]


@dataclass
class FormCandidate:
    frame: Frame
    target_id: str
    score: int
    has_name: bool
    has_email: bool
    has_phone: bool
    in_dialog: bool
    heading: str
    fields: list[dict[str, Any]]
    submit_id: str | None


def _scan_frame_for_forms(frame: Frame, frame_idx: int) -> list[FormCandidate]:
    """Inspect a frame (including open shadow roots) for viable vehicle inquiry forms."""
    try:
        raw_forms = frame.evaluate(
            """(frameIdx) => {
                function queryAllDeep(root, selector) {
                    const out = [];
                    function walk(node) {
                        if (!node) return;
                        if (node.querySelectorAll) {
                            for (const el of node.querySelectorAll(selector)) out.push(el);
                        }
                        const children = node.querySelectorAll ? node.querySelectorAll('*') : [];
                        for (const c of children) {
                            if (c.shadowRoot) walk(c.shadowRoot);
                        }
                    }
                    walk(root);
                    return out;
                }

                function isTrulyVisible(el) {
                    if (!el) return false;
                    const rect = el.getBoundingClientRect();
                    if (rect.width < 2 || rect.height < 2) return false;
                    const st = window.getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                    if (el.getAttribute('aria-hidden') === 'true') return false;
                    // Check honeypot offscreen positioning
                    if (rect.left < -500 || rect.top < -500) return false;
                    return true;
                }

                function getFieldMeta(el, rootContainer) {
                    const id = el.id || '';
                    let labelText = '';
                    if (id) {
                        try {
                            const lbl = rootContainer.querySelector(`label[for="${CSS.escape(id)}"]`) ||
                                        document.querySelector(`label[for="${CSS.escape(id)}"]`);
                            if (lbl) labelText += ' ' + (lbl.innerText || lbl.textContent || '');
                        } catch (e) {}
                    }
                    const parentLabel = el.closest('label');
                    if (parentLabel) labelText += ' ' + (parentLabel.innerText || parentLabel.textContent || '');
                    const labelledBy = el.getAttribute('aria-labelledby');
                    if (labelledBy) {
                        const ref = document.getElementById(labelledBy);
                        if (ref) labelText += ' ' + (ref.innerText || '');
                    }
                    // Nearby label/span in same field wrapper
                    const wrapper = el.closest('.form-group, .field, .input-group, .gfield, [class*="field" i], div');
                    let wrapperText = '';
                    if (wrapper && wrapper.querySelectorAll('input, textarea, select').length <= 2) {
                        const lbl = wrapper.querySelector('label, .label, [class*="label" i]');
                        if (lbl) wrapperText = (lbl.innerText || '').trim();
                    }

                    return {
                        tag: el.tagName.toLowerCase(),
                        type: (el.getAttribute('type') || '').toLowerCase(),
                        name: el.getAttribute('name') || '',
                        id: id,
                        placeholder: el.getAttribute('placeholder') || '',
                        ariaLabel: el.getAttribute('aria-label') || '',
                        autocomplete: el.getAttribute('autocomplete') || '',
                        labelText: (labelText + ' ' + wrapperText).replace(/\\s+/g, ' ').trim(),
                        required: el.hasAttribute('required') || el.getAttribute('aria-required') === 'true',
                        maxLength: el.maxLength > 0 ? el.maxLength : null,
                        checked: Boolean(el.checked),
                        disabled: Boolean(el.disabled),
                        readOnly: Boolean(el.readOnly),
                    };
                }

                // Clear any stale attributes from earlier scans in this frame
                for (const stale of queryAllDeep(document, '[data-dl-field], [data-dl-target], [data-dl-submit]')) {
                    stale.removeAttribute('data-dl-field');
                    stale.removeAttribute('data-dl-target');
                    stale.removeAttribute('data-dl-submit');
                }

                // Collect candidate form roots: real <form> tags + dialog/lead containers without <form>
                const containers = [];
                const seen = new Set();
                for (const f of queryAllDeep(document, 'form')) {
                    containers.push(f);
                    seen.add(f);
                }
                for (const c of queryAllDeep(document, '[role="dialog"], .modal.show, [aria-modal="true"], [class*="lead-form" i], [class*="inquiry" i]')) {
                    if (seen.has(c) || c.querySelector('form')) continue;
                    if (c.querySelectorAll('input, textarea').length >= 2) {
                        containers.push(c);
                        seen.add(c);
                    }
                }

                const results = [];
                let counter = 0;

                for (const container of containers) {
                    const formIdx = counter++;
                    if (!isTrulyVisible(container)) continue;

                    const inputs = Array.from(container.querySelectorAll('input, textarea, select'));
                    const visibleInputs = inputs.filter(el => {
                        const t = (el.getAttribute('type') || '').toLowerCase();
                        if (['hidden', 'submit', 'button', 'reset', 'image', 'file'].includes(t)) return false;
                        if (el.disabled || el.readOnly) return false;
                        if (el.getAttribute('tabindex') === '-1' && !['checkbox', 'radio', 'select-one'].includes(el.type)) return false;
                        return isTrulyVisible(el);
                    });

                    if (visibleInputs.length === 0) continue;

                    const metas = visibleInputs.map(el => getFieldMeta(el, container));
                    const containerText = (container.innerText || '').replace(/\\s+/g, ' ').slice(0, 1200);
                    const inFooterOrHeader = Boolean(container.closest('footer, header, nav'));
                    const modalAncestor = container.closest('[role="dialog"], .modal, [aria-modal="true"], .di-modal-content, [id*="modal" i], [class*="modal" i], [class*="dialog" i], [class*="popup" i]');
                    const outerModal = container.closest('[role="dialog"], .modal.show, [aria-modal="true"], #di-modal, .di-modal-content');
                    const modalEl = outerModal || modalAncestor;
                    const inDialog = Boolean(
                        modalEl && (
                            modalEl.matches('[role="dialog"], .modal.show, [aria-modal="true"], #di-modal, .di-modal-content') ||
                            ['fixed', 'absolute'].includes(window.getComputedStyle(modalEl).position) ||
                            parseInt(window.getComputedStyle(modalEl).zIndex || '0', 10) >= 10
                        )
                    );

                    // Hard reject search, login, credit/finance application, or promo reward popups
                    const modalContextText = modalEl ? (modalEl.innerText || '').slice(0, 800) : '';
                    if (/reward\\s*card|reward\\s*code|visa\\s*reward|gift\\s*card|sweepstakes|spin\\s*to\\s*win/i.test(containerText + ' ' + modalContextText)) continue;
                    const hasPassword = metas.some(m => m.type === 'password');
                    const hasSearch = metas.length === 1 && (metas[0].type === 'search' || /search|keyword/i.test(metas[0].name + ' ' + metas[0].placeholder));
                    const isCreditApp = /social\\s*security|\\bssn\\b|gross\\s*(monthly|annual)\\s*income|date\\s*of\\s*birth|driver'?s?\\s*licen/i.test(containerText);
                    if (hasPassword || hasSearch || isCreditApp) continue;

                    // Classify fields
                    let hasFirst = false, hasLast = false, hasFull = false, hasEmail = false, hasPhone = false, hasComments = false;
                    const taggedFields = [];
                    for (let i = 0; i < visibleInputs.length; i++) {
                        const el = visibleInputs[i];
                        const m = metas[i];
                        const descriptor = `${m.name} ${m.id} ${m.placeholder} ${m.ariaLabel} ${m.labelText} ${m.autocomplete}`.toLowerCase();

                        let kind = 'other';
                        if (m.tag === 'select') {
                            kind = 'select';
                        } else if (m.type === 'checkbox') {
                            kind = 'checkbox';
                        } else if (m.type === 'radio') {
                            kind = 'radio';
                        } else if (/\\b(zip|postal)\\b/.test(descriptor)) {
                            kind = 'zip';
                        } else if (m.type === 'email' || /e-?mail/.test(descriptor)) {
                            kind = 'email';
                            hasEmail = true;
                        } else if (m.type === 'tel' || /\\b(phone|mobile|cell|telephone|tel)\\b/.test(descriptor)) {
                            kind = 'phone';
                            hasPhone = true;
                        } else if (m.tag === 'textarea' || /comment|message|question|note|inquiry|how can we help/.test(descriptor)) {
                            kind = 'comments';
                            hasComments = true;
                        } else if (/first[\\s_-]*name|fname|given[\\s_-]*name|\\bfirst\\b/.test(descriptor) || m.autocomplete === 'given-name') {
                            kind = 'first_name';
                            hasFirst = true;
                        } else if (/last[\\s_-]*name|lname|surname|family[\\s_-]*name|\\blast\\b/.test(descriptor) || m.autocomplete === 'family-name') {
                            kind = 'last_name';
                            hasLast = true;
                        } else if (/full[\\s_-]*name|your[\\s_-]*name|customer[\\s_-]*name|\\bname\\b/.test(descriptor) || m.autocomplete === 'name') {
                            if (!/user|dealer|company|vehicle|make|model/.test(descriptor)) {
                                kind = 'full_name';
                                hasFull = true;
                            }
                        }

                        const fieldTag = `f${frameIdx}-${formIdx}-${i}`;
                        taggedFields.push({
                            fieldTag,
                            kind,
                            tag: m.tag,
                            type: m.type,
                            descriptor: descriptor.slice(0, 140),
                            required: m.required,
                            checked: m.checked,
                            maxLength: m.maxLength,
                            name: m.name,
                            elIdx: i,
                        });
                    }

                    const hasName = hasFirst || hasLast || hasFull;
                    if (!(hasEmail || hasPhone)) continue;
                    if (!hasName && !(hasEmail && hasPhone)) continue;

                    // Locate submit button inside container, or in enclosing modal/wrapper (e.g., DealerInspire replaced-submit-btn)
                    let submitEl = null;
                    const searchRoots = [container];
                    if (container.parentElement) searchRoots.push(container.parentElement);
                    if (container.parentElement && container.parentElement.parentElement) searchRoots.push(container.parentElement.parentElement);
                    if (modalEl && !searchRoots.includes(modalEl)) searchRoots.push(modalEl);
                    let bestSubScore = -999;
                    for (const sRoot of searchRoots) {
                        const submitCandidates = Array.from(
                            sRoot.querySelectorAll('button, input[type="submit"], input[type="button"], [role="button"], a.btn, a.button')
                        ).filter(isTrulyVisible);
                        for (const btn of submitCandidates) {
                            const bType = (btn.getAttribute('type') || '').toLowerCase();
                            const bText = (btn.innerText || btn.value || btn.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                            if (/^(close|cancel|reset|clear|back|previous|dismiss)$/i.test(bText)) continue;
                            let s = 0;
                            if (bType === 'submit') s += 60;
                            if (/submit|send|confirm|request|get|unlock|check|inquire|schedule|contact|continue|next|availab/i.test(bText)) s += 50;
                            if (btn.tagName.toLowerCase() === 'button') s += 15;
                            if (s > bestSubScore) {
                                bestSubScore = s;
                                submitEl = btn;
                            }
                        }
                        if (submitEl && bestSubScore >= 15) break;
                    }
                    if (!submitEl || bestSubScore < 15) continue;

                    // Only tag DOM elements once the form container is accepted
                    const targetId = `dl-form-${frameIdx}-${formIdx}`;
                    container.setAttribute('data-dl-target', targetId);
                    const submitId = `dl-sub-${frameIdx}-${formIdx}`;
                    submitEl.setAttribute('data-dl-submit', submitId);
                    for (const tf of taggedFields) {
                        visibleInputs[tf.elIdx].setAttribute('data-dl-field', tf.fieldTag);
                    }

                    let heading = '';
                    const hEl = container.querySelector('h1, h2, h3, h4, legend, [class*="title" i], [class*="heading" i]');
                    if (hEl) heading = (hEl.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!heading && inDialog) {
                        const dlg = container.closest('[role="dialog"], .modal.show, [aria-modal="true"]');
                        const dh = dlg ? dlg.querySelector('h1, h2, h3, h4, .modal-title') : null;
                        if (dh) heading = (dh.innerText || '').replace(/\\s+/g, ' ').trim();
                    }

                    let score = 0;
                    if (hasName) score += 35;
                    if (hasEmail) score += 35;
                    if (hasPhone) score += 25;
                    if (hasComments) score += 15;
                    if (inDialog) score += 55;
                    const clsAndId = `${container.className || ''} ${container.id || ''}`;
                    if (/lead|contact|inquir|availab|quote|price/i.test(clsAndId)) score += 25;
                    if (/availab|e-?price|quote|inquir|more info|contact|test drive|vehicle|interest/i.test(heading + ' ' + containerText.slice(0, 250))) {
                        score += 40;
                    }
                    if (inFooterOrHeader && !inDialog) score -= 90;
                    if (/newsletter|subscribe|mailing list/i.test(heading + ' ' + containerText) && !(hasName && (hasPhone || hasComments))) score -= 120;
                    if (/reward card|gift card|sweepstakes/i.test(heading + ' ' + containerText)) score -= 120;
                    if (/trade-?in|value your trade|credit|payment calculat/i.test(heading)) score -= 80;

                    results.push({
                        targetId,
                        score,
                        hasName,
                        hasEmail,
                        hasPhone,
                        inDialog,
                        heading: heading.slice(0, 100),
                        fields: taggedFields,
                        submitId,
                    });
                }

                return results;
            }""",
            frame_idx,
        )
    except Exception:
        return []

    candidates: list[FormCandidate] = []
    for item in raw_forms or []:
        candidates.append(
            FormCandidate(
                frame=frame,
                target_id=item["targetId"],
                score=item["score"],
                has_name=item["hasName"],
                has_email=item["hasEmail"],
                has_phone=item["hasPhone"],
                in_dialog=item["inDialog"],
                heading=item["heading"],
                fields=item["fields"],
                submit_id=item["submitId"],
            )
        )
    return candidates


def find_best_lead_form(page: Page) -> FormCandidate | None:
    """Scan main frame and all accessible iframes for the highest-scoring lead form."""
    all_candidates: list[FormCandidate] = []
    for idx, frame in enumerate(iter_accessible_frames(page)):
        all_candidates.extend(_scan_frame_for_forms(frame, idx))

    viable = [c for c in all_candidates if c.score >= 50]
    if not viable:
        return None
    viable.sort(key=lambda c: c.score, reverse=True)
    return viable[0]


def _find_inquiry_ctas(page: Page) -> list[tuple[Frame, str, str, int]]:
    """Find and tag visible VDP inquiry CTA buttons/links across frames."""
    ctas: list[tuple[Frame, str, str, int]] = []
    for f_idx, frame in enumerate(iter_accessible_frames(page)):
        try:
            items = frame.evaluate(
                """(fIdx) => {
                    function queryAllDeep(root, selector) {
                        const out = [];
                        function walk(node) {
                            if (!node) return;
                            if (node.querySelectorAll) {
                                for (const el of node.querySelectorAll(selector)) out.push(el);
                                for (const c of node.querySelectorAll('*')) {
                                    if (c.shadowRoot) walk(c.shadowRoot);
                                }
                            }
                        }
                        walk(root);
                        return out;
                    }
                    const out = [];
                    const els = queryAllDeep(document, 'button, a, [role="button"], input[type="button"]');
                    let count = 0;
                    for (const el of els) {
                        if (el.closest('header, footer, nav, [role="navigation"]')) continue;
                        const cls = String(el.className || '').toLowerCase();
                        if (/ggchat|livechat|chat-btn|chat_button/.test(cls)) continue;
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 10 || rect.height < 10) continue;
                        const st = window.getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) continue;
                        const text = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                        if (!text || text.length > 60) continue;
                        const tagId = `dl-cta-${fIdx}-${count++}`;
                        el.setAttribute('data-dl-cta', tagId);
                        const href = (el.getAttribute('href') || '').trim();
                        const isExternalNav = Boolean(href && !href.startsWith('#') && !href.toLowerCase().startsWith('javascript:'));
                        out.push({ tagId, text, isExternalNav, href });
                    }
                    return out;
                }""",
                f_idx,
            )
        except Exception:
            continue

        for item in items or []:
            text = item["text"]
            if CTA_NEGATIVE_PATTERN.search(text):
                continue
            score = 0
            for pat, pts in CTA_PRIORITY_PATTERNS:
                if pat.search(text):
                    score = max(score, pts)
            if score > 0:
                if item.get("isExternalNav") and re.search(r"/contact", item.get("href") or "", re.I):
                    score -= 70
                ctas.append((frame, item["tagId"], text, score))

    ctas.sort(key=lambda x: x[3], reverse=True)
    # Deduplicate by CTA text keeping highest score
    seen_texts: set[str] = set()
    unique: list[tuple[Frame, str, str, int]] = []
    for c in ctas:
        norm = c[2].lower()
        if norm in seen_texts:
            continue
        seen_texts.add(norm)
        unique.append(c)
    return unique


def _detect_visible_captcha(page: Page) -> str | None:
    """Detect interactive CAPTCHA challenges (ignoring invisible reCAPTCHA badges)."""
    for frame in iter_accessible_frames(page):
        url = (frame.url or "").lower()
        # Visible reCAPTCHA bframe challenge or visible anchor checkbox
        if "recaptcha" in url and "bframe" in url:
            try:
                vis = frame.evaluate("() => window.innerWidth > 50 && window.innerHeight > 50")
                if vis:
                    return "reCAPTCHA challenge visible"
            except Exception:
                pass
        if "hcaptcha.com" in url or "challenges.cloudflare.com" in url:
            return f"CAPTCHA iframe detected ({url[:60]})"

        try:
            has_visible_widget = frame.evaluate(
                """() => {
                    const widgets = document.querySelectorAll('.g-recaptcha:not([data-size="invisible"]), .h-captcha, .cf-turnstile');
                    for (const w of widgets) {
                        if (w.closest('.grecaptcha-badge')) continue;
                        const r = w.getBoundingClientRect();
                        if (r.width > 40 && r.height > 40) return true;
                    }
                    return false;
                }"""
            )
            if has_visible_widget:
                return "Visible interactive CAPTCHA widget present"
        except Exception:
            continue
    return None


def _fill_form(candidate: FormCandidate, contact: ContactInfo) -> list[str]:
    """Fill all detected fields in the chosen FormCandidate using Playwright interactions."""
    frame = candidate.frame
    filled_log: list[str] = []
    seen_radio_names: set[str] = set()

    for field in candidate.fields:
        kind = field["kind"]
        locator = frame.locator(f'[data-dl-field="{field["fieldTag"]}"]').first

        try:
            if not locator.is_visible(timeout=500):
                continue
        except Exception:
            continue

        try:
            if kind == "first_name":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.fill(contact.first_name, timeout=2000)
                locator.dispatch_event("change")
                filled_log.append(f"first_name={contact.first_name}")
            elif kind == "last_name":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.fill(contact.last_name, timeout=2000)
                locator.dispatch_event("change")
                filled_log.append(f"last_name={contact.last_name}")
            elif kind == "full_name":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.fill(contact.full_name, timeout=2000)
                locator.dispatch_event("change")
                filled_log.append(f"full_name={contact.full_name}")
            elif kind == "email":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.fill(contact.email, timeout=2000)
                locator.dispatch_event("change")
                filled_log.append(f"email={contact.email}")
            elif kind == "phone":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.click(timeout=1500)
                locator.fill(contact.phone, timeout=2000)
                # Some masked phone inputs need sequential typing if fill left it empty
                val = locator.input_value(timeout=1000)
                if not re.sub(r"\D", "", val):
                    locator.fill("", timeout=1000)
                    locator.press_sequentially(contact.phone, delay=25)
                locator.dispatch_event("change")
                locator.dispatch_event("blur")
                filled_log.append(f"phone={contact.phone}")
            elif kind == "zip":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.fill(contact.zip_code, timeout=2000)
                locator.dispatch_event("change")
                filled_log.append(f"zip={contact.zip_code}")
            elif kind == "comments":
                locator.scroll_into_view_if_needed(timeout=1500)
                locator.fill(contact.comments, timeout=2000)
                locator.dispatch_event("change")
                filled_log.append("comments=<filled>")
            elif kind == "select":
                chosen = _select_best_option(frame, field["fieldTag"])
                if chosen:
                    filled_log.append(f"select={chosen}")
            elif kind == "checkbox":
                desc = field["descriptor"]
                is_consent = bool(
                    field["required"]
                    or re.search(r"agree|consent|terms|privacy|policy|acknowledge|accept|authorize", desc, re.I)
                )
                is_marketing_opt_in = bool(re.search(r"newsletter|special offers|marketing updates", desc, re.I)) and not field["required"]
                if is_consent and not is_marketing_opt_in and not field["checked"]:
                    locator.scroll_into_view_if_needed(timeout=1500)
                    locator.check(force=True, timeout=1500)
                    filled_log.append("checkbox=<checked>")
            elif kind == "radio":
                r_name = field.get("name") or field["fieldTag"]
                if r_name not in seen_radio_names:
                    desc = field["descriptor"]
                    if "email" in desc or field["required"]:
                        locator.check(force=True, timeout=1500)
                        seen_radio_names.add(r_name)
                        filled_log.append(f"radio={r_name}")
        except Exception:
            continue

    return filled_log


def _select_best_option(frame: Frame, field_tag: str) -> str | None:
    """Pick a sensible non-placeholder option for a <select> if currently unselected."""
    try:
        choice = frame.evaluate(
            """(tag) => {
                const sel = document.querySelector(`[data-dl-field="${tag}"]`);
                if (!sel) return null;
                const current = (sel.value || '').trim();
                const currentText = sel.selectedOptions && sel.selectedOptions[0] ? sel.selectedOptions[0].text.trim() : '';
                const isPlaceholder = !current || /^(select|choose|--|please)/i.test(currentText);
                if (!isPlaceholder) return null;

                const options = Array.from(sel.options).filter(o => !o.disabled && o.value.trim() !== '' && !/^(select|choose|--|please)/i.test(o.text.trim()));
                if (options.length === 0) return null;
                const preferred = options.find(o => /email|either|any|new|availab/i.test(o.text)) || options[0];
                return preferred.value;
            }""",
            field_tag,
        )
        if choice is not None:
            frame.locator(f'[data-dl-field="{field_tag}"]').first.select_option(choice, timeout=2000)
            return str(choice)
    except Exception:
        pass
    return None


def _collect_confirmation_evidence(
    page: Page,
    initial_url: str,
    initial_text_snapshot: str,
    network_posts: list[dict[str, Any]],
    candidate: FormCandidate,
) -> tuple[SubmissionStatus, bool, list[str], list[str], FailureReason | None]:
    """Analyze DOM, URL, and network responses to determine whether submission was confirmed."""
    evidence: list[str] = []
    errors: list[str] = []

    current_url = page.url
    url_changed = current_url.rstrip("/") != initial_url.rstrip("/")
    if url_changed and re.search(r"thank|confirm|success|submitted", current_url, re.I):
        evidence.append(f"Redirected to confirmation URL: {current_url}")

    # Inspect visible text across all accessible frames
    combined_frames_text = ""
    for frame in iter_accessible_frames(page):
        try:
            txt = frame.evaluate("() => (document.body ? document.body.innerText : '') || ''")
            combined_frames_text += "\n" + (txt or "")
        except Exception:
            continue

    # Look for newly appearing confirmation phrases (avoid matching raw JS/HTML template strings)
    for pat in CONFIRMATION_PATTERNS:
        for m in pat.finditer(combined_frames_text):
            snippet_start = max(0, m.start() - 25)
            snippet_end = min(len(combined_frames_text), m.end() + 75)
            snippet = re.sub(r"\s+", " ", combined_frames_text[snippet_start:snippet_end]).strip()
            if 'class="' in snippet or "'+t" in snippet or "</p>" in snippet:
                continue
            if not pat.search(initial_text_snapshot) or url_changed:
                evidence.append(f"Confirmation text: '{snippet}'")
                break
        if evidence and any(e.startswith("Confirmation text:") for e in evidence):
            break

    # Check if the target form disappeared (e.g., modal closed or replaced by thank-you message)
    form_still_visible = False
    try:
        form_loc = candidate.frame.locator(f'[data-dl-target="{candidate.target_id}"]').first
        if form_loc.count() > 0 and form_loc.is_visible(timeout=400):
            form_still_visible = True
    except Exception:
        form_still_visible = False

    # Check for validation errors or server rejection messages (on form OR redirected page)
    error_search_text = combined_frames_text if (url_changed or not form_still_visible) else ""
    if form_still_visible:
        try:
            form_text = candidate.frame.locator(f'[data-dl-target="{candidate.target_id}"]').first.inner_text(timeout=1000)
            error_search_text = form_text + "\n" + error_search_text
        except Exception:
            pass
    for epat in ERROR_TEXT_PATTERNS:
        em = epat.search(error_search_text)
        if em:
            errors.append(f"Form error text: '{em.group(0)}'")

    if form_still_visible:
        try:
            invalid_count = candidate.frame.evaluate(
                """(tid) => {
                    const f = document.querySelector(`[data-dl-target="${tid}"]`);
                    if (!f) return 0;
                    return f.querySelectorAll('[aria-invalid="true"], .is-invalid, .error input, input.error, .field-validation-error').length;
                }""",
                candidate.target_id,
            )
            if invalid_count and int(invalid_count) > 0:
                errors.append(f"{invalid_count} invalid field indicator(s) still visible")
        except Exception:
            pass

    # Check network POST responses
    good_posts = [p for p in network_posts if 200 <= p["status"] < 300]
    bad_posts = [p for p in network_posts if p["status"] >= 400]
    for gp in good_posts:
        body_hint = gp.get("body", "")
        if re.search(r'"(success|ok|created|lead|status)"', body_hint, re.I) or gp["status"] in (200, 201, 202, 204):
            evidence.append(f"HTTP {gp['status']} POST to {gp['url'][:90]}")
    for bp in bad_posts:
        errors.append(f"HTTP {bp['status']} POST to {bp['url'][:90]}")

    captcha_after = _detect_visible_captcha(page)
    if captcha_after and not evidence:
        errors.append(captcha_after)
        return SubmissionStatus.FAILED, False, evidence, errors, FailureReason.CAPTCHA_BLOCKED

    if errors and not any("Confirmation text" in e for e in evidence):
        reason = FailureReason.VALIDATION_ERROR if any("error text" in e.lower() or "invalid field" in e.lower() for e in errors) else FailureReason.SUBMIT_ERROR
        return SubmissionStatus.FAILED, False, evidence, errors, reason

    # Explicit confirmation text or confirmation URL redirect
    has_explicit_confirmation = any("Confirmation text" in e or "confirmation URL" in e for e in evidence)
    if has_explicit_confirmation:
        return SubmissionStatus.CONFIRMED, True, evidence, errors, None

    if not form_still_visible and good_posts:
        evidence.append("Form closed/submitted and received 2xx POST response")
        return SubmissionStatus.CONFIRMED, True, evidence, errors, None

    if good_posts or not form_still_visible:
        if not form_still_visible:
            evidence.append("Form disappeared after submit")
        return SubmissionStatus.UNCONFIRMED_SUBMITTED, False, evidence, errors, None

    return (
        SubmissionStatus.FAILED,
        False,
        evidence,
        errors or ["No confirmation text, redirect, or 2xx submission response detected"],
        FailureReason.SUBMIT_ERROR,
    )


def submit_vdp_inquiry(
    page: Page,
    contact: ContactInfo,
    dry_run: bool = False,
    max_cta_attempts: int = 4,
) -> tuple[SubmissionStatus, bool, list[str], list[str], FailureReason | None, dict]:
    """Find an inquiry form on the VDP (inline or via CTA modal), fill it, submit, and verify confirmation."""
    dismiss_overlays(page)
    initial_url = page.url
    try:
        initial_text = page.evaluate("() => (document.body ? document.body.innerText : '') || ''")
    except Exception:
        initial_text = ""

    candidate = find_best_lead_form(page)
    opened_via_cta: str | None = None

    # If no high-confidence inline form is immediately visible, try VDP inquiry CTA buttons
    if candidate is None or candidate.score < 95:
        ctas = _find_inquiry_ctas(page)
        for frame, tag_id, cta_text, _score in ctas[:max_cta_attempts]:
            try:
                btn = frame.locator(f'[data-dl-cta="{tag_id}"]').first
                if not btn.is_visible(timeout=500):
                    continue
                try:
                    btn.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                    page.wait_for_timeout(150)
                except Exception:
                    btn.scroll_into_view_if_needed(timeout=1500)
                try:
                    btn.click(timeout=3000)
                except Exception:
                    dismiss_overlays(page)
                    try:
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(250)
                    except Exception:
                        pass
                    try:
                        btn.click(timeout=2500)
                    except Exception:
                        btn.click(force=True, timeout=2500)
                new_candidate = None
                for _ in range(9):
                    page.wait_for_timeout(700)
                    new_candidate = find_best_lead_form(page)
                    if new_candidate and (candidate is None or new_candidate.score >= candidate.score):
                        break
                if new_candidate and (candidate is None or new_candidate.score >= candidate.score):
                    candidate = new_candidate
                    opened_via_cta = cta_text
                    break
                # If clicking the CTA navigated away from the VDP without revealing a form, return to the VDP
                if page.url.rstrip("/") != initial_url.rstrip("/"):
                    try:
                        page.go_back(wait_until="domcontentloaded", timeout=8000)
                        wait_for_settle(page, max_wait_ms=1500)
                    except Exception:
                        pass
                else:
                    # Close any non-form modal/drawer opened by this CTA before trying the next CTA
                    try:
                        page.keyboard.press("Escape")
                        page.evaluate("""() => {
                            for (const btn of document.querySelectorAll('[role="dialog"] button[aria-label*="close" i], .modal.show button.close, .modal.show .btn-close, [class*="modal" i] [aria-label*="close" i]')) {
                                const r = btn.getBoundingClientRect();
                                if (r.width > 0 && r.height > 0) btn.click();
                            }
                        }""")
                        page.wait_for_timeout(300)
                    except Exception:
                        pass
            except Exception:
                continue

    if candidate is None:
        return (
            SubmissionStatus.FAILED,
            False,
            [],
            ["No vehicle inquiry form found on VDP (inline or via CTA)"],
            FailureReason.NO_FORM_FOUND,
            {},
        )

    captcha_pre = _detect_visible_captcha(page)
    filled_fields = _fill_form(candidate, contact)

    meta: dict[str, Any] = {
        "form_score": candidate.score,
        "form_heading": candidate.heading,
        "opened_via_cta": opened_via_cta,
        "in_dialog": candidate.in_dialog,
        "filled_fields": filled_fields,
    }

    if dry_run:
        return (
            SubmissionStatus.UNCONFIRMED_SUBMITTED,
            False,
            ["Dry-run mode: form filled without clicking submit"],
            [],
            None,
            meta,
        )

    if captcha_pre:
        return (
            SubmissionStatus.FAILED,
            False,
            [],
            [captcha_pre],
            FailureReason.CAPTCHA_BLOCKED,
            meta,
        )

    # Capture POST/PUT responses triggered by submission
    network_posts: list[dict[str, Any]] = []

    def on_response(resp: Response) -> None:
        try:
            req = resp.request
            if req.method.upper() in ("POST", "PUT"):
                url = resp.url
                # Skip known analytics, conversion pixels, and ad-tech trackers
                if any(
                    trk in url.lower()
                    for trk in (
                        "google-analytics", "analytics.google.com", "doubleclick", "facebook.com/tr",
                        "bing.com", "clarity.ms", "hotjar", "segment.io", "tiktok.com",
                        "google.com/pagead", "google.com/rmkt", "google.com/ccm", "google.com/measurement",
                        "google.com/recaptcha", "googleadservices.com", "bam.nr-data.net",
                        "alb.reddit.com", "flashtalking.com", "purecars.com", "shiftdigitalapps.io",
                        "capig.stape.biz", "insight.adsrvr.org", "launchdarkly.com", "audioeye.com",
                        "pixall", "termly.io", "amazonaws.com/", "phone-swap-service",
                        "tealiumiq.com", "orb.ee/collect", "trialfire.com", "treasuredata.com",
                        "l4ad.info", "fraudblocker.com", "dealeralchemist.com", "run.app/events",
                        "autoid.com", "idrove.it", "prodregistryv2.org", "bzr.openai.com",
                    )
                ):
                    return
                body_text = ""
                try:
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "json" in ctype or "text" in ctype:
                        body_text = resp.text()[:500]
                except Exception:
                    pass
                network_posts.append({"url": url, "status": resp.status, "body": body_text})
        except Exception:
            pass

    page.on("response", on_response)
    try:
        submit_loc = candidate.frame.locator(f'[data-dl-submit="{candidate.submit_id}"]').first
        submit_loc.scroll_into_view_if_needed(timeout=1500)
        submit_loc.click(timeout=4000)
        # Poll up to ~7s for async AJAX/GravityForms submission to finish rendering confirmation or validation error
        for _ in range(10):
            page.wait_for_timeout(700)
            status_probe, _, _, errs_probe, _ = _collect_confirmation_evidence(
                page=page,
                initial_url=initial_url,
                initial_text_snapshot=initial_text,
                network_posts=network_posts,
                candidate=candidate,
            )
            if status_probe == SubmissionStatus.CONFIRMED or errs_probe:
                break
        wait_for_settle(page, max_wait_ms=1500)
    except Exception as exc:
        page.remove_listener("response", on_response)
        return (
            SubmissionStatus.FAILED,
            False,
            [],
            [f"Failed clicking submit button: {exc}"],
            FailureReason.SUBMIT_ERROR,
            meta,
        )
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass

    status, confirmed, evidence, errors, failure_reason = _collect_confirmation_evidence(
        page=page,
        initial_url=initial_url,
        initial_text_snapshot=initial_text,
        network_posts=network_posts,
        candidate=candidate,
    )

    # One smart retry if a required (or dynamically revealed TCPA) checkbox was missed and validation complained
    if status == SubmissionStatus.FAILED and failure_reason == FailureReason.VALIDATION_ERROR:
        retried_checkbox = False
        try:
            cbs = candidate.frame.locator(f'[data-dl-target="{candidate.target_id}"] input[type="checkbox"]')
            for idx in range(cbs.count()):
                cb = cbs.nth(idx)
                try:
                    if cb.is_visible(timeout=300) and not cb.is_checked():
                        cb.scroll_into_view_if_needed(timeout=1000)
                        cb.check(force=True, timeout=1000)
                        retried_checkbox = True
                except Exception:
                    continue
        except Exception:
            pass
        if retried_checkbox:
            network_posts.clear()
            page.on("response", on_response)
            try:
                candidate.frame.locator(f'[data-dl-submit="{candidate.submit_id}"]').first.click(timeout=3000)
                for _ in range(8):
                    page.wait_for_timeout(700)
                    st_p, _, _, er_p, _ = _collect_confirmation_evidence(
                        page=page,
                        initial_url=initial_url,
                        initial_text_snapshot=initial_text,
                        network_posts=network_posts,
                        candidate=candidate,
                    )
                    if st_p == SubmissionStatus.CONFIRMED or er_p:
                        break
                wait_for_settle(page, max_wait_ms=1500)
            except Exception:
                pass
            finally:
                try:
                    page.remove_listener("response", on_response)
                except Exception:
                    pass
            status, confirmed, evidence, errors, failure_reason = _collect_confirmation_evidence(
                page=page,
                initial_url=initial_url,
                initial_text_snapshot=initial_text,
                network_posts=network_posts,
                candidate=candidate,
            )

    meta["network_posts"] = [{"url": p["url"], "status": p["status"]} for p in network_posts]
    return status, confirmed, evidence, errors, failure_reason, meta
