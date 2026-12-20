# dealer-lead

`dealer-lead` is a Python command-line tool for testing new-vehicle inquiry forms. Give it a dealership homepage and it uses Playwright to find the new inventory, choose one vehicle, open its vehicle details page (VDP), and fill an inquiry. It reports what the website showed after submission. All decisions use rules over page content, links, and browser responses. No language model or API key is required.

**Both commands submit by default.** Use only sites and contact details you have permission to test. Start with the local demo below. On a live site, `--dry-run` skips the final submit click, but the browser still interacts with the site, may accept cookies or check consent boxes, and enters contact data that page scripts can read.

See the [project explanation](PROJECT_EXPLANATION.md) for a worked example, source map, scoring rules, and a guide to diagnosing failures.

## Install and verify

Use **Python 3.11 or newer**. Run the commands from the directory containing [pyproject.toml](pyproject.toml).

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Replace `-3.12` with your installed Python version if needed.

**macOS or Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
```

**In the activated environment**

```sh
python -m pip install -e ".[dev]"
python -m playwright install chromium
dealer-lead --help
python -m pytest -v
```

The browser launcher tries Google Chrome, Microsoft Edge, then Playwright Chromium. The six tests use a real headless browser against local HTTP fixtures. The `dev` extra provides pytest, which the demo also uses. For CLI use alone, install with `python -m pip install -e .`.

## Try the CLI locally

The repository includes a simulated dealership called Metro Toyota. In the first terminal, start its test server. Leave it running while you try the commands below.

```sh
python -c "from http.server import ThreadingHTTPServer; from tests.conftest import DEALERCOM_PAGES, _make_handler; ThreadingHTTPServer(('127.0.0.1', 8765), _make_handler(DEALERCOM_PAGES)).serve_forever()"
```

In a second terminal, open the same directory, activate the same environment, and run a preview.

```sh
dealer-lead submit http://127.0.0.1:8765 --dry-run -v --output-json artifacts/preview.json
```

Look for **2026 Toyota Camry SE** and `Dry-run mode: form filled without clicking submit`. The status is `unconfirmed_submitted` and `confirmed` is `false`. That is the expected preview result.

To exercise the final click against the **local mock site**, run the following command.

```sh
dealer-lead submit http://127.0.0.1:8765 -v --output-json artifacts/result.json --screenshots-dir screenshots
```

The mock site returns HTTP 200 from `/api/lead` and displays a thank-you message. The expected status is `confirmed`.

### Run a batch

With the same server running, save this example as `urls.txt` in UTF-8.

```text
# Start from the homepage
http://127.0.0.1:8765

# Start from the new inventory page
http://127.0.0.1:8765/new-inventory/index.htm
```

```sh
dealer-lead batch urls.txt --dry-run -v --output-json artifacts/batch.json
```

The CLI processes lines in order, skips blanks and lines starting with `#`, and starts a fresh browser for each URL. Duplicate entries run again. Expect two unconfirmed previews and zero failures. Stop the mock server with **Ctrl+C** in the first terminal.

For an authorized site, replace the local URL with its full homepage URL. Use `--headed --dry-run -v` to inspect the selected vehicle and form before allowing submission. A validation retry can check **all visible unchecked boxes** in the selected form, including optional ones.

## Command reference

Both `dealer-lead submit URL` and `dealer-lead batch FILE` accept the following options unless indicated.

| Option | Behavior or default |
| --- | --- |
| `--dry-run` | Fill the selected form and skip the final submit click. |
| `--headed` | Show the browser. Runs headless by default. |
| `-v`, `--verbose` | Print each stage, duration, and outcome. |
| `--timeout-ms` | Navigation timeout in milliseconds. Defaults to `25000` per navigation. |
| `--output-json PATH` | Write a result object for `submit` or an ordered array for `batch`. Replaces an existing file. |
| `--screenshots-dir DIR` | Try to save a final viewport PNG per site. Early load failures may have no image. |
| `--first-name`, `--last-name` | Default to `Test` and `Lead`. |
| `--email`, `--phone`, `--zip-code` | Default to `testlead.qa@mailinator.com`, `3125550199`, and `60601`. |
| `--comments` | `submit` only. Overrides the [default availability and pricing message](dealer_lead/models.py). |

**Keep outputs private.** JSON traces can contain names, email addresses, phone numbers, ZIP codes, and URLs. Screenshots can show form values. The repository ignores `artifacts/` and `screenshots/`.

## Interpret the result

| JSON `status` | What it means |
| --- | --- |
| `confirmed` | The browser observed confirmation text, a qualifying redirect, or a closed form with a successful response. Delivery to the dealership's customer system remains unverified. |
| `unconfirmed_submitted` | A preview reached the fill step, or the evidence after a click was inconclusive. Check `confirmation_evidence` before retrying to avoid duplicate inquiries. |
| `failed` | A step failed or the site rejected the request. Inspect `failure_reason`, `errors`, and the last entry in `steps`. |

For a completed `submit` run, exit code `1` means `failed` and `0` covers both other statuses. **A completed batch can exit with `0` even if sites failed.** Check each JSON result. A file with no usable URLs exits with `1`.

If a run stops early, use the [failure guide](PROJECT_EXPLANATION.md#diagnosing-a-run). For browser launch errors, run `python -m playwright install chromium` in the active environment. If the shell cannot find `dealer-lead`, try `python -m dealer_lead.cli --help`.
