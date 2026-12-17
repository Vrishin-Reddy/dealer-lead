# dealer-lead

A deterministic, **zero-LLM** CLI tool built with Python and Playwright that accepts any car dealership homepage URL, automatically navigates to its new vehicle inventory, opens a new vehicle details page (VDP), submits a test inquiry as **Test Lead**, and reports whether the site confirmed the submission.

## Why Zero LLM Calls?

The entire pipeline uses deterministic DOM/URL scoring, Shadow DOM and iframe traversal, state-aware modal/overlay handling, and network/DOM confirmation verification. There are **zero LLM or external AI API calls**, keeping execution fast, predictable, offline-testable, and free of API keys or token costs.

## How It Works

1. **Homepage -> New Inventory (`dealer_lead/pipeline/homepage.py`)**
   - Launches Chrome/Chromium via Playwright, detects anti-bot/WAF challenge pages, and dismisses cookie banners and promotional popups.
   - Scores navigation and page links (including expanding hover/click dropdown menus) to locate the new vehicle inventory listing while excluding used/CPO, service, finance, and specials links. Falls back to standard dealership inventory paths when menus are JS-only.
   - Waits for client-rendered SPAs (e.g., React/Algolia/SmartPath) to populate vehicle cards before validating the page.

2. **New Inventory -> Vehicle Details Page (`dealer_lead/pipeline/inventory.py`)**
   - Scores visible vehicle links using VINs, year/make/model titles, prices, and VDP URL structures while filtering out SRP action triggers (payment calculators, trade-in, Carfax, pagination).
   - Automatically traverses intermediate model-showcase pages (such as Toyota SmartPath or model-filter hubs) to reach an individual vehicle's VDP.

3. **VDP Inquiry Submission & Verification (`dealer_lead/pipeline/vdp_form.py`)**
   - Scans the main document, accessible `<iframe>`s, and open Shadow DOMs for an inline vehicle lead form (ignoring search bars, login forms, newsletter footers, and credit applications).
   - If no inline form is present, clicks prioritized VDP inquiry CTAs (`Check Availability`, `Confirm Availability`, `Get Today's Price`, `Get More Information`, `I'm Interested`, `Request More Info`, `Schedule Test Drive`) and polls for the opened modal or form.
   - Fills contact fields (`Test` / `Lead` / `Test Lead`, email, phone, ZIP, comments, required `<select>` options, and required consent/TCPA checkboxes—including dynamically revealed TCPA checkboxes on retry—while skipping hidden honeypot inputs).
   - Monitors HTTP `POST`/`PUT` responses, URL redirects, DOM confirmation banners, and validation/rejection error messages to classify the outcome honestly as `confirmed`, `unconfirmed_submitted`, or `failed`.

## Setup

Requires Python 3.11+ and Playwright browsers (uses locally installed Google Chrome / Microsoft Edge when available for better compatibility with dealership WAFs, falling back to Playwright Chromium).

```bash
git clone <your-repo-url>
cd dealer-lead
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
playwright install chromium
```

## Usage

### Single dealership URL

```bash
dealer-lead submit https://www.seattlehyundai.com -v
```

### Batch file of dealership URLs

Create a `urls.txt` file with one homepage URL per line:

```bash
dealer-lead batch urls.txt -v --output-json results.json --screenshots-dir screenshots/
```

### Useful options

- `--dry-run`: Navigate to the VDP and fill the inquiry form without clicking Submit.
- `--headed`: Show the browser window during execution.
- `--first-name`, `--last-name`, `--email`, `--phone`, `--zip-code`, `--comments`: Override default test contact details (defaults to `Test Lead`, `testlead.qa@mailinator.com`, `3125550199`, `60601`).
- `--timeout-ms`: Page navigation timeout in milliseconds (default `25000`).
- `--screenshots-dir`: Save final state screenshots per site.
- `--output-json`: Export structured `SubmissionResult` JSON traces.

## What Was Tested

### 1. Local Multi-Archetype Integration Suite (`pytest`)
All 6 end-to-end tests in [tests/test_pipeline_mock_sites.py](tests/test_pipeline_mock_sites.py) pass against local HTTP test servers simulating diverse dealership architectures:
- Dropdown navigation + inline AJAX form + cookie banner + hidden honeypot (`Dealer.com`-style) -> `confirmed`
- Delayed JS SRP + CTA modal + required checkbox validation retry + thank-you redirect (`DealerOn`-style) -> `confirmed`
- Intermediate model-showcase hop + `<iframe>` lead form with full-name and `<select>` fields -> `confirmed`
- Visible interactive CAPTCHA challenge -> honestly reported as `failed` (`captcha_blocked`)
- SPA `<div>`-based modal without `<form>` tag + `type="tel"` ZIP field + background widget collision guard -> `confirmed`
- External submit button outside `<form>` (`DealerInspire` `replaced-submit-btn` pattern) + `/confirm` redirect showing a server rejection banner -> honestly reported as `failed` (`validation_error`)

Run the test suite with:

```bash
pytest
```

### 2. Live Dealership Verification (10 Real US Dealerships)
Tested live end-to-end (zero manual steps after entering each homepage URL) across 10 diverse US dealerships spanning multiple OEMs and platforms (**8/10 confirmed**):

| # | Dealership Homepage | Platform / Flow Observed | Outcome | Confirmation Evidence |
|---|---|---|---|---|
| 1 | `https://www.seattlehyundai.com` | Dealer.com (modal CTA) | **Confirmed** | Modal confirmation text + `HTTP 200 POST /form/confirm.htm` |
| 2 | `https://www.kianorthaustin.com` | Dealer.com (modal CTA) | **Confirmed** | Modal confirmation text + `HTTP 200 POST /form/confirm.htm` |
| 3 | `https://www.friendlychevy.com` | Dealer.com (`Get Today's Price`) | **Confirmed** | Modal confirmation text + `HTTP 200 POST /form/confirm.htm` |
| 4 | `https://www.edvoyleskiachamblee.com` | DealerInspire (`Check Availability`) | **Confirmed** | Redirect to `/thank-you-for-your-interest/` + confirmation text |
| 5 | `https://www.bmwofaustin.com` | DealerInspire (`I'm Interested`) | **Confirmed** | Redirect to thank-you page + `HTTP 202 POST /leads/submit` |
| 6 | `https://www.austinsubaru.com` | DealerInspire (`Message Us`) | **Confirmed** | Redirect to `/thank-you-for-your-inquiry/` + confirmation text |
| 7 | `https://www.burientoyota.com` | WordPress / DealerAlchemist (inline) | **Confirmed** | Inline confirmation text + `HTTP 200 POST /wp-admin/admin-ajax.php` |
| 8 | `https://www.fieldsbmwnorthfield.com` | Dealer.com (`Request More Info` + dynamic TCPA retry) | **Confirmed** | Modal confirmation text + `HTTP 200 POST /contact-form-confirm.htm` |
| 9 | `https://www.group1toyotanorthaustin.com` | Cloudflare Turnstile interstitial | **Failed** | `bot_blocked` (`just a moment...`) on homepage |
| 10 | `https://www.bobrohrmanschaumburgford.com` | DealerOn (`Confirm Availability`) | **Failed** | `submit_error` (`HTTP 400 POST /api/lead/save/...`) |

## Known Limitations

- **Hard Anti-Bot / CAPTCHA Walls**: Sites protected by Cloudflare interactive Turnstile challenges, visible reCAPTCHA v2/hCaptcha puzzles, or strict IP/TLS WAF blocks are intentionally reported as `bot_blocked` or `captcha_blocked` rather than attempting to bypass security controls.
- **Strict Backend Contact Validation**: Some dealership backends reject synthetic `555` exchange numbers (via `libphonenumber` checks) or disposable email domains (note: `@example.com` is blocked by several Cox/Dealer.com CRMs due to RFC 7505 null-MX checks, which is why the default test email uses `testlead.qa@mailinator.com`; you can override `--email` and `--phone` on the CLI).
- **Conversational-Only / Digital-Retailing-Only VDPs**: A small subset of dealerships replace standard HTML lead forms on VDPs with multi-turn AI chat widgets or gated digital-retailing payment flows without a traditional form.
- **Cross-Origin Third-Party Iframes**: Forms hosted inside restricted cross-origin iframes that block script access cannot be inspected via DOM evaluation.
