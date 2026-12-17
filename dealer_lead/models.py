"""Data models and configuration for dealer_lead."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class SubmissionStatus(str, Enum):
    CONFIRMED = "confirmed"
    UNCONFIRMED_SUBMITTED = "unconfirmed_submitted"
    FAILED = "failed"


class FailureReason(str, Enum):
    HOMEPAGE_LOAD_FAILED = "homepage_load_failed"
    BOT_BLOCKED = "bot_blocked"
    NO_INVENTORY_FOUND = "no_inventory_found"
    NO_VDP_FOUND = "no_vdp_found"
    NO_FORM_FOUND = "no_form_found"
    CAPTCHA_BLOCKED = "captcha_blocked"
    VALIDATION_ERROR = "validation_error"
    SUBMIT_ERROR = "submit_error"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class ContactInfo(BaseModel):
    first_name: str = "Test"
    last_name: str = "Lead"
    email: str = "testlead.qa@mailinator.com"
    phone: str = "3125550199"
    zip_code: str = "60601"
    comments: str = (
        "Hello, I am interested in checking availability and pricing on this new vehicle. "
        "Please contact me via email. (Test Lead)"
    )

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class RunConfig(BaseModel):
    headless: bool = True
    timeout_ms: int = 25000
    step_timeout_ms: int = 15000
    dry_run: bool = False
    screenshots_dir: Optional[str] = None
    max_vdp_attempts: int = 3
    max_cta_attempts: int = 4
    slow_mo_ms: int = 0


class StepTrace(BaseModel):
    step: str
    success: bool
    url: Optional[str] = None
    detail: str = ""
    duration_ms: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class SubmissionResult(BaseModel):
    input_url: str
    status: SubmissionStatus
    confirmed: bool = False
    failure_reason: Optional[FailureReason] = None
    homepage_url: Optional[str] = None
    inventory_url: Optional[str] = None
    vdp_url: Optional[str] = None
    vehicle_title: Optional[str] = None
    confirmation_evidence: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    steps: list[StepTrace] = Field(default_factory=list)
    duration_ms: int = 0
    screenshot_path: Optional[str] = None
