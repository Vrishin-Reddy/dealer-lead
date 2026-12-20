# How dealer-lead works

A dealership can have a working homepage and a broken inquiry flow. `dealer-lead` tests the path a shopper takes from that homepage to a specific new vehicle. It answers two questions. **How far did the browser get? What evidence did the site give that it accepted the inquiry?**

The [README](README.md) covers setup and commands. This guide follows the [local demo](README.md#try-the-cli-locally) through the code and shows where to look when a result surprises you.

## Flowchart from URL to lead submission

[Open the full-size flowchart](docs/lead-flow.svg) · [Jump to the worked example](#follow-one-inquiry)

Follow one URL from top to bottom. The four numbered steps match the CLI trace. Red boxes show failures and their reasons. The two amber paths share the status `unconfirmed_submitted`. A dry run skips the final click, while the other path follows a click with inconclusive evidence.

```mermaid
---
config:
  htmlLabels: false
  flowchart:
    curve: linear
    nodeSpacing: 26
    rankSpacing: 34
    wrappingWidth: 320
---
flowchart TD
    accTitle: From dealership URL to lead submission
    accDescr: Each URL runs in a fresh browser. Find new inventory, choose one vehicle, fill the inquiry, then preview or submit. A validation error can trigger one checkbox retry. The runner reports confirmed, unconfirmed_submitted, or failed.

    Start["Enter one URL or take the next batch URL"]
    Start --> Home["1. Open the homepage<br/>Normalize the URL and start Playwright<br/>Check for blocks and dismiss popups"]
    Home -->|Load failed or blocked| LoadFail["homepage_load_failed<br/>or bot_blocked"]
    Home -->|Ready| Inv["2. Find new inventory<br/>Check the page, then try up to 5 ranked<br/>links and common paths as needed"]
    Inv -->|Listing verified| Car["3. Open a vehicle details page<br/>Try up to 3 ranked links per listing<br/>Follow one model listing if needed"]
    Inv -->|Missing or blocked| NoInv["no_inventory_found<br/>or bot_blocked"]
    Car -->|No match| NoCar["no_vdp_found"]
    Car -->|Vehicle verified| Scan["4. Find the inquiry form<br/>Scan the page, frames<br/>and open shadow roots"]
    Scan --> Strong{"Form score<br/>at least 95?"}
    Strong -->|Yes| Fill["Check for CAPTCHA<br/>Fill contact fields and choose options"]
    Strong -->|No| Buttons["Try up to 4 inquiry buttons<br/>Rescan after each click"]
    Buttons -->|Best score at least 50| Fill
    Buttons -->|No eligible form| NoForm["no_form_found"]
    Fill --> Dry{"Dry run?"}
    Dry -->|Yes| Preview["Skip the final click<br/>unconfirmed_submitted"]
    Dry -->|No| Challenge{"CAPTCHA<br/>detected?"}
    Challenge -->|No| Click["Monitor POST and PUT responses<br/>Click Submit"]
    Challenge -->|Yes| Captcha["captcha_blocked"]
    Click -->|Click failed| ClickFail["submit_error"]
    Click -->|Clicked| Inspect["Check page text, URL, form visibility,<br/>validation errors and responses"]
    Inspect --> Retry{"First validation error<br/>with a visible<br/>unchecked box?"}
    Retry -->|No| Outcome{"Final evidence?"}
    Retry -->|Yes| Check["Check visible unchecked boxes<br/>Retry once if any box changed"]
    Check --> Inspect
    Outcome -->|Success text or redirect,<br/>or form closed with 2xx| Success["confirmed"]
    Outcome -->|Form closed alone<br/>or HTTP 2xx alone| Unclear["unconfirmed_submitted"]
    Outcome -->|Blocking error, CAPTCHA<br/>or no evidence| Failure["failed"]

    classDef stage fill:#eaf3ff,stroke:#3565a5,color:#102e54,stroke-width:1.5px
    classDef decision fill:#f5f3ff,stroke:#7661ae,color:#342458
    classDef stop fill:#fff0ef,stroke:#bb454a,color:#861e2a
    classDef warn fill:#fff6de,stroke:#c28020,color:#754609
    classDef ok fill:#e1f7ec,stroke:#188361,color:#09533c
    classDef entry fill:#143253,stroke:#143253,color:#ffffff
    class Home,Inv,Car,Scan,Buttons,Fill,Click,Inspect,Check stage
    class Strong,Dry,Challenge,Retry,Outcome decision
    class LoadFail,NoInv,NoCar,NoForm,Captcha,ClickFail,Failure stop
    class Preview,Unclear warn
    class Success ok
    class Start entry
```

Each path returns a `SubmissionResult` with the steps attempted, any evidence or errors, and a screenshot path when available. The CLI prints the result and can write JSON. In a batch, it repeats the flow in a fresh browser for each URL and summarizes all results at the end.

The [confirmation rules](#how-confirmation-is-decided) explain which signal takes priority when the site shows both a confirmation and an error.

## Follow one inquiry

In the Metro Toyota fixture, the homepage has a cookie banner, a hidden inventory menu, and links to service and finance. The inventory has two cars. The Camry page has both an inquiry form and a newsletter signup. The program has to choose the right link and the right form before it can evaluate the response.

| Trace step | What the browser did in the local demo | What the trace recorded |
| --- | --- | --- |
| `load_homepage` | Opened the homepage and dismissed the cookie banner. | One overlay dismissed. |
| `open_new_inventory` | Followed the New Inventory link to `/new-inventory/index.htm`. | Link score `310`, two prices and two vehicle identification numbers (VINs). |
| `open_vdp` | Opened the first equally ranked vehicle, a 2026 Toyota Camry SE. | Link score `535`, a year in the heading and one distinct VIN. |
| `submit_inquiry` | Filled the inline inquiry, skipped the hidden field, and clicked Check Availability. | Form score `175`, a thank-you message and an HTTP 200 response from `/api/lead`. |

The mock site's final message includes “Thank you, Test Lead!” The result is `confirmed`. Running the same route with `--dry-run` stops after filling, so the last step still succeeds but `confirmed` is `false`. A successful step and a confirmed inquiry answer different questions.

## Source map

[pyproject.toml](pyproject.toml) registers `dealer-lead` as `dealer_lead.cli:app`. The CLI and a Python caller share the same synchronous runner.

| File | Responsibility |
| --- | --- |
| [cli.py](dealer_lead/cli.py) | Typer parses arguments. Rich prints traces and summaries. The CLI writes JSON and controls exit codes. |
| [models.py](dealer_lead/models.py) | Pydantic defines contact data, run settings, step traces, and results. Enums define statuses and failure reasons. |
| [runner.py](dealer_lead/runner.py) | `run_dealership_submission` coordinates the four stages, records elapsed time, and returns a `SubmissionResult` on each handled path. |
| [browser.py](dealer_lead/browser.py) | Creates and closes the Playwright session, normalizes URLs, waits for rendering, checks for block pages, and dismisses overlays. |
| [pipeline/homepage.py](dealer_lead/pipeline/homepage.py) | `navigate_to_new_inventory` ranks inventory links and checks the destination. |
| [pipeline/inventory.py](dealer_lead/pipeline/inventory.py) | `open_vehicle_details_page` ranks vehicle links and checks for a single-vehicle page. |
| [pipeline/vdp_form.py](dealer_lead/pipeline/vdp_form.py) | `submit_vdp_inquiry` finds the form, fills it, handles the final click, and classifies the response. |
| [tests/conftest.py](tests/conftest.py) | Hosts six simulated dealerships on temporary loopback ports. |
| [tests/test_pipeline_mock_sites.py](tests/test_pipeline_mock_sites.py) | Calls the same runner as the CLI and asserts the outcomes. |

## How the four stages make decisions

The browser extracts page content with JavaScript. Python and JavaScript apply fixed rules to rank candidates. Each stage uses a different scoring scale. A score helps order candidates within that stage and carries no probability of success.

### 1. Load the homepage

The runner trims the URL, adds `https://` when the scheme is missing, and rejects empty input. Each invocation launches a new browser and context with a 1440 × 900 viewport, US English, and the America/Chicago time zone.

Navigation waits for the initial HTML document, then briefly for loading and network activity to settle. The runner checks the title and first part of the visible text for known challenge phrases. It attempts to close popups and accept cookie prompts before it inspects the links.

### 2. Find new inventory

A search results page (SRP) lists vehicles or models. The homepage scanner reads anchor text, accessible labels, URLs, visibility, and location in the navigation. It favors new inventory on the same site and penalizes used vehicles, specials, finance, and unrelated pages.

In the demo, the hidden menu link earns 125 points for “New Inventory”, 120 for the path, 30 for being in navigation, and 35 for being on the same site. That totals **310** even without a visibility bonus. The link already exists in the page, so the browser can follow it without opening the dropdown.

- If the starting URL and content already indicate new inventory, this stage can finish without following a link.
- If the best link scores below 120 or there are no candidates, the scanner tries opening menus and scans again.
- It tries up to five ranked links, then up to seven common paths on the original site, skipping paths already tried.
- It waits for JavaScript listings and looks for groups of years, prices, VINs, details links, or availability counts. Two qualifying content signals suffice, or one with an inventory-like URL.

### 3. Open a vehicle details page

The inventory scanner looks for visible, same-site links outside headers, footers, and navigation. It rewards detail URLs, VINs, stock numbers, prices, and vehicle-card headings or text. It filters out actions such as payment calculators, pagination, and trade-in links.

The runner tries up to three candidates per listing by default. If a link opens another listing, such as a page filtered to Ford F-150s, it can search one level deeper when the strongest new candidate scores at least 90.

To accept a destination, the URL must change, the page must show an inquiry signal such as a form, iframe, or inquiry button, and there must be a vehicle-specific clue. A details URL, a recognized year in the title or heading, or one to four distinct VINs can supply that clue. The code also rejects recognizable sold, missing, and multi-vehicle pages.

### 4. Find, fill, and evaluate the form

The scanner checks the main document, attached frames, and open shadow roots for visible forms or form-like dialogs. A candidate needs a submit control and either a name with email or phone, or both email and phone. The newsletter signup in the demo has only an email field, so it drops out here.

Forms scoring at least 50 remain eligible. If the best score is below 95 or no form qualifies, the browser tries up to four distinct calls to action (CTAs), starting with phrases like “Check Availability” and “Get Today's Price”. It scans again as each dialog opens. The visible submit control can sit outside the form.

The scanner tags controls with temporary `data-dl-*` attributes. It uses labels, placeholders, names, types, and autocomplete hints to classify fields. ZIP recognition comes before phone recognition because some sites implement ZIP fields as `type="tel"`. The filler skips hidden, disabled, and read-only fields and can select dropdown options and check consent boxes.

**Submission has side effects.** Dry runs return after the fill attempt, before the pre-click CAPTCHA failure branch. During a normal run, a detected challenge can stop the final click. After a validation error, the code may check every visible unchecked checkbox in the form and retry once. That retry can include optional marketing choices. Review the form and use controlled test data.

## How confirmation is decided

`_collect_confirmation_evidence` compares the page with a snapshot taken before form discovery. It looks at visible text across frames, changes in the top-level URL, form visibility, validation messages, and HTTP responses. The listener records POST and PUT responses during submission and filters known tracking URLs. The displayed evidence labels both methods as `POST`.

The following rules apply in order after the click. A validation error can trigger the single retry described above.

| First matching condition | Outcome |
| --- | --- |
| A CAPTCHA appears and there is no supporting evidence. | `failed` with `captcha_blocked` |
| Errors appear without matching confirmation text, even on a confirmation-looking URL. | `failed` with `validation_error` or `submit_error` |
| Confirmation text matches, or the URL changes to a qualifying confirmation address. | `confirmed` |
| The form disappears and a monitored response is HTTP 2xx. | `confirmed` |
| Only one of those last two signals is present. | `unconfirmed_submitted` |
| No qualifying signal appears. | `failed` with `submit_error` |

For example, the BMW fixture posts to `/contact-form-confirm.htm` and receives HTTP 200, but the page says it could not process the request. The result is `validation_error`. Conversely, matching confirmation text can coexist with recorded errors. Check both `confirmation_evidence` and `errors`. The tool has no connection to the dealer's customer relationship management (CRM) system to verify delivery.

## Diagnosing a run

Start with the last entry in `steps`. Each `StepTrace` includes `step`, `success`, `url`, `detail`, `duration_ms`, and `metadata`. Early failures can leave the list empty. Compare `input_url`, `homepage_url`, `inventory_url`, `vdp_url`, and `vehicle_title` with the expected path. The last step's URL can point to a confirmation page while `vdp_url` still identifies the vehicle.

| `failure_reason` | Where to look first |
| --- | --- |
| `homepage_load_failed` | Check the full URL, including `http://` for a local server, and whether the site is reachable. |
| `bot_blocked` | Review the homepage or inventory challenge in the screenshot. Use an approved test environment. |
| `no_inventory_found` | Inspect `metadata.tried` for the ranked links and fallback paths. Check whether listings loaded. |
| `no_vdp_found` | Inspect candidate titles and URLs in `metadata.tried`. Check whether the listing links to an individual vehicle. |
| `no_form_found` | Check for a visible contact form and submit control. Chat-only flows and closed shadow roots can prevent discovery. |
| `captcha_blocked` | The runner detected a challenge. Use a test fixture or an approved staging configuration. |
| `validation_error` | Read `errors` for rejected values and compare the form with `metadata.filled_fields`. |
| `submit_error` | Look for a click error, response failure, or missing confirmation. Check `metadata.network_posts` when available. |

`timeout` and `unknown` are also defined in `FailureReason`, but the current runner does not assign them. Browser startup and filesystem exceptions can interrupt the command before it writes JSON. Screenshots are optional, and `screenshot_path` can be null.

Three practical limits affect diagnosis.

- **Timing.** `--timeout-ms` applies to individual navigations. Multiple candidates, rendering waits, and form polling can make the total duration much longer.
- **Coverage.** Many rules assume English labels, dollar prices, and model years from 2020 through 2028. Live layouts change. Form filling is best effort, so inspect `filled_fields` before assuming every required input was populated.
- **Trust.** The browser context ignores HTTPS certificate errors and launches with `--no-sandbox`. Use trusted test environments. The response listener can also see unrelated background requests, so inspect the recorded URLs before treating a response as lead evidence.

## Using the runner from Python

With the [local demo server](README.md#try-the-cli-locally) running, this example prints the same stage names as the verbose CLI.

```python
from dealer_lead.models import ContactInfo, RunConfig
from dealer_lead.runner import run_dealership_submission

result = run_dealership_submission(
    url="http://127.0.0.1:8765",
    contact=ContactInfo(first_name="Test", last_name="Lead"),
    config=RunConfig(dry_run=True),
)

print(result.status.value, result.confirmed)
for step in result.steps:
    print(step.step, step.success, step.detail)
```

`RunConfig` exposes four settings beyond the CLI options. `step_timeout_ms` defaults to `15000` for Playwright actions without an explicit timeout. `max_vdp_attempts` defaults to `3`, `max_cta_attempts` to `4`, and `slow_mo_ms` to `0`. Omitting `config` enables submission.

## Testing changes

Run `python -m pytest -v` from the repository root. The tests use real browser interactions with local HTML and JavaScript. A failure status is the correct outcome for the last two scenarios below.

| Fixture | Behavior exercised | Expected result |
| --- | --- | --- |
| Metro Toyota | Hidden inventory link, cookie banner, hidden trap input, inline form, asynchronous request | `confirmed` |
| Lakeside Honda | Delayed listings, modal form, agreement checkbox, thank-you page | `confirmed` |
| Summit Ford | Model listing, second inventory page, iframe, full name, contact preference | `confirmed` |
| Apex Mazda | Dialog without a `<form>` tag, competing widget, telephone-style ZIP input | `confirmed` |
| Kia challenge | Visible CAPTCHA widget on the vehicle page | `failed` / `captcha_blocked` |
| Crestline BMW | External button and a rejection on a confirmation URL | `failed` / `validation_error` |

To reproduce a new layout, add a path-to-HTML dictionary in [conftest.py](tests/conftest.py), start it with `serve_site(pages)` in a test, and assert the selected URL and evidence or failure reason. Run the relevant case first, for example `python -m pytest -v -k external_submit`, then run the full suite. The six tests exercise the runner directly. CLI exit codes, batch serialization, and preview behavior need separate checks.

## Historical live-site results

The earlier README recorded eight confirmations and two failures in ten live attempts. These observations are preserved for context. They have no recorded test date and do not establish current site behavior or a general success rate. The local test suite does not contact these dealerships.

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
