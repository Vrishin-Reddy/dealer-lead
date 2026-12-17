"""End-to-end tests against diverse simulated dealership platforms."""

from __future__ import annotations

from dealer_lead.models import ContactInfo, FailureReason, RunConfig, SubmissionStatus
from dealer_lead.runner import run_dealership_submission
from tests.conftest import (
    CAPTCHA_BLOCKED_PAGES,
    DEALERCOM_PAGES,
    DEALERON_PAGES,
    EXTERNAL_SUBMIT_ERROR_PAGES,
    IFRAME_ARCHETYPE_PAGES,
    SPA_DIV_FORM_PAGES,
)


def test_dealercom_dropdown_inline_ajax_confirmed(serve_site) -> None:
    base_url = serve_site(DEALERCOM_PAGES)
    res = run_dealership_submission(base_url, ContactInfo(), RunConfig(headless=True))
    assert res.status == SubmissionStatus.CONFIRMED
    assert res.confirmed is True
    assert res.inventory_url and "/new-inventory/index.htm" in res.inventory_url
    assert res.vdp_url and "2026-Toyota-Camry" in res.vdp_url
    assert any("Test Lead" in ev or "Thank you" in ev for ev in res.confirmation_evidence)


def test_dealeron_modal_checkbox_retry_and_redirect_confirmed(serve_site) -> None:
    base_url = serve_site(DEALERON_PAGES)
    res = run_dealership_submission(base_url, ContactInfo(), RunConfig(headless=True))
    assert res.status == SubmissionStatus.CONFIRMED
    assert res.confirmed is True
    assert res.inventory_url and "/searchnew.aspx" in res.inventory_url
    assert res.vdp_url and "/vehicle-details/" in res.vdp_url
    assert any("thank" in ev.lower() for ev in res.confirmation_evidence)


def test_model_showcase_hop_and_iframe_form_confirmed(serve_site) -> None:
    base_url = serve_site(IFRAME_ARCHETYPE_PAGES)
    res = run_dealership_submission(base_url, ContactInfo(), RunConfig(headless=True))
    assert res.status == SubmissionStatus.CONFIRMED
    assert res.confirmed is True
    assert res.vdp_url and "/vdp/new-2026-ford-f150-" in res.vdp_url
    assert any("submitted" in ev.lower() for ev in res.confirmation_evidence)


def test_visible_captcha_fails_honestly(serve_site) -> None:
    base_url = serve_site(CAPTCHA_BLOCKED_PAGES)
    res = run_dealership_submission(base_url, ContactInfo(), RunConfig(headless=True))
    assert res.status == SubmissionStatus.FAILED
    assert res.confirmed is False
    assert res.failure_reason == FailureReason.CAPTCHA_BLOCKED


def test_spa_div_form_without_form_tag_confirmed(serve_site) -> None:
    base_url = serve_site(SPA_DIV_FORM_PAGES)
    res = run_dealership_submission(base_url, ContactInfo(), RunConfig(headless=True))
    assert res.status == SubmissionStatus.CONFIRMED, f"Failed: {res.failure_reason} {res.errors} {res.steps}"
    assert res.confirmed is True
    assert any("thank you" in ev.lower() for ev in res.confirmation_evidence)


def test_external_submit_button_and_confirm_url_error_rejected(serve_site) -> None:
    base_url = serve_site(EXTERNAL_SUBMIT_ERROR_PAGES)
    res = run_dealership_submission(base_url, ContactInfo(), RunConfig(headless=True))
    assert res.status == SubmissionStatus.FAILED
    assert res.confirmed is False
    assert res.failure_reason == FailureReason.VALIDATION_ERROR
    assert any("unable to process" in err.lower() or "please try again" in err.lower() for err in res.errors)
