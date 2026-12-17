"""End-to-end orchestrator running stages 1-4 for a dealership URL."""

from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import urlparse

from dealer_lead.browser import (
    detect_bot_block,
    dismiss_overlays,
    goto_and_settle,
    launch_browser_session,
    normalize_url,
)
from dealer_lead.models import (
    ContactInfo,
    FailureReason,
    RunConfig,
    StepTrace,
    SubmissionResult,
    SubmissionStatus,
)
from dealer_lead.pipeline.homepage import navigate_to_new_inventory
from dealer_lead.pipeline.inventory import open_vehicle_details_page
from dealer_lead.pipeline.vdp_form import submit_vdp_inquiry


def _ms_since(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _save_screenshot(page, screenshots_dir: str | None, input_url: str) -> str | None:
    if not screenshots_dir:
        return None
    out_dir = Path(screenshots_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    host = re.sub(r"[^a-zA-Z0-9.-]+", "_", urlparse(input_url).hostname or "site")
    ts = int(time.time())
    path = out_dir / f"{host}_{ts}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:
        return None


def run_dealership_submission(
    url: str,
    contact: ContactInfo | None = None,
    config: RunConfig | None = None,
) -> SubmissionResult:
    """Run the full 4-stage pipeline on a single dealership homepage URL."""
    contact = contact or ContactInfo()
    config = config or RunConfig()
    overall_start = time.perf_counter()
    steps: list[StepTrace] = []

    try:
        target_url = normalize_url(url)
    except ValueError as exc:
        return SubmissionResult(
            input_url=url,
            status=SubmissionStatus.FAILED,
            failure_reason=FailureReason.HOMEPAGE_LOAD_FAILED,
            errors=[str(exc)],
            duration_ms=_ms_since(overall_start),
        )

    homepage_url: str | None = None
    inventory_url: str | None = None
    vdp_url: str | None = None
    vehicle_title: str | None = None
    screenshot_path: str | None = None

    with launch_browser_session(config) as (_pw, _browser, _ctx, page):
        # Stage 1: Load homepage
        t0 = time.perf_counter()
        loaded = goto_and_settle(page, target_url, timeout_ms=config.timeout_ms)
        if not loaded:
            steps.append(
                StepTrace(
                    step="load_homepage",
                    success=False,
                    url=target_url,
                    detail="Timed out or failed loading homepage",
                    duration_ms=_ms_since(t0),
                )
            )
            return SubmissionResult(
                input_url=url,
                status=SubmissionStatus.FAILED,
                failure_reason=FailureReason.HOMEPAGE_LOAD_FAILED,
                errors=["Failed to load dealership homepage"],
                steps=steps,
                duration_ms=_ms_since(overall_start),
            )

        bot_block = detect_bot_block(page)
        if bot_block:
            screenshot_path = _save_screenshot(page, config.screenshots_dir, target_url)
            steps.append(
                StepTrace(
                    step="load_homepage",
                    success=False,
                    url=page.url,
                    detail=f"Blocked by anti-bot challenge ({bot_block})",
                    duration_ms=_ms_since(t0),
                )
            )
            return SubmissionResult(
                input_url=url,
                status=SubmissionStatus.FAILED,
                failure_reason=FailureReason.BOT_BLOCKED,
                homepage_url=page.url,
                errors=[f"Anti-bot wall detected on homepage: {bot_block}"],
                steps=steps,
                duration_ms=_ms_since(overall_start),
                screenshot_path=screenshot_path,
            )

        dismissed = dismiss_overlays(page)
        homepage_url = page.url
        steps.append(
            StepTrace(
                step="load_homepage",
                success=True,
                url=homepage_url,
                detail=f"Loaded homepage (dismissed {dismissed} overlays)",
                duration_ms=_ms_since(t0),
            )
        )

        # Stage 2: Navigate to New Vehicle Inventory
        t1 = time.perf_counter()
        inv_ok, inv_detail, inv_meta = navigate_to_new_inventory(page, timeout_ms=config.timeout_ms)
        if not inv_ok:
            screenshot_path = _save_screenshot(page, config.screenshots_dir, target_url)
            steps.append(
                StepTrace(
                    step="open_new_inventory",
                    success=False,
                    url=page.url,
                    detail=inv_detail,
                    duration_ms=_ms_since(t1),
                    metadata=inv_meta,
                )
            )
            return SubmissionResult(
                input_url=url,
                status=SubmissionStatus.FAILED,
                failure_reason=FailureReason.NO_INVENTORY_FOUND,
                homepage_url=homepage_url,
                errors=[inv_detail],
                steps=steps,
                duration_ms=_ms_since(overall_start),
                screenshot_path=screenshot_path,
            )

        bot_block = detect_bot_block(page)
        if bot_block:
            screenshot_path = _save_screenshot(page, config.screenshots_dir, target_url)
            steps.append(
                StepTrace(
                    step="open_new_inventory",
                    success=False,
                    url=page.url,
                    detail=f"Anti-bot challenge on inventory page ({bot_block})",
                    duration_ms=_ms_since(t1),
                )
            )
            return SubmissionResult(
                input_url=url,
                status=SubmissionStatus.FAILED,
                failure_reason=FailureReason.BOT_BLOCKED,
                homepage_url=homepage_url,
                inventory_url=page.url,
                errors=[f"Anti-bot wall detected on inventory page: {bot_block}"],
                steps=steps,
                duration_ms=_ms_since(overall_start),
                screenshot_path=screenshot_path,
            )

        inventory_url = page.url
        steps.append(
            StepTrace(
                step="open_new_inventory",
                success=True,
                url=inventory_url,
                detail=inv_detail,
                duration_ms=_ms_since(t1),
                metadata=inv_meta,
            )
        )

        # Stage 3: Pick a vehicle and open VDP
        t2 = time.perf_counter()
        vdp_ok, vdp_detail, vehicle_title, vdp_meta = open_vehicle_details_page(
            page, timeout_ms=config.timeout_ms, max_attempts=config.max_vdp_attempts
        )
        if not vdp_ok:
            screenshot_path = _save_screenshot(page, config.screenshots_dir, target_url)
            steps.append(
                StepTrace(
                    step="open_vdp",
                    success=False,
                    url=page.url,
                    detail=vdp_detail,
                    duration_ms=_ms_since(t2),
                    metadata=vdp_meta,
                )
            )
            return SubmissionResult(
                input_url=url,
                status=SubmissionStatus.FAILED,
                failure_reason=FailureReason.NO_VDP_FOUND,
                homepage_url=homepage_url,
                inventory_url=inventory_url,
                errors=[vdp_detail],
                steps=steps,
                duration_ms=_ms_since(overall_start),
                screenshot_path=screenshot_path,
            )

        vdp_url = page.url
        steps.append(
            StepTrace(
                step="open_vdp",
                success=True,
                url=vdp_url,
                detail=vdp_detail,
                duration_ms=_ms_since(t2),
                metadata=vdp_meta,
            )
        )

        # Stage 4: Submit inquiry on VDP
        t3 = time.perf_counter()
        status, confirmed, evidence, errors, failure_reason, form_meta = submit_vdp_inquiry(
            page=page,
            contact=contact,
            dry_run=config.dry_run,
            max_cta_attempts=config.max_cta_attempts,
        )
        screenshot_path = _save_screenshot(page, config.screenshots_dir, target_url)
        steps.append(
            StepTrace(
                step="submit_inquiry",
                success=status != SubmissionStatus.FAILED,
                url=page.url,
                detail="; ".join(evidence or errors),
                duration_ms=_ms_since(t3),
                metadata=form_meta,
            )
        )

        return SubmissionResult(
            input_url=url,
            status=status,
            confirmed=confirmed,
            failure_reason=failure_reason,
            homepage_url=homepage_url,
            inventory_url=inventory_url,
            vdp_url=vdp_url,
            vehicle_title=vehicle_title,
            confirmation_evidence=evidence,
            errors=errors,
            steps=steps,
            duration_ms=_ms_since(overall_start),
            screenshot_path=screenshot_path,
        )
