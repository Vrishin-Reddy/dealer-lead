"""Command-line interface for dealer-lead."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from dealer_lead.models import ContactInfo, RunConfig, SubmissionResult, SubmissionStatus
from dealer_lead.runner import run_dealership_submission

app = typer.Typer(
    name="dealer-lead",
    help="Deterministic CLI to navigate any dealership homepage to a new vehicle VDP and submit a test inquiry.",
    add_completion=False,
)
console = Console()


def _print_result(res: SubmissionResult, verbose: bool = False) -> None:
    color = {
        SubmissionStatus.CONFIRMED: "green",
        SubmissionStatus.UNCONFIRMED_SUBMITTED: "yellow",
        SubmissionStatus.FAILED: "red",
    }[res.status]

    console.print(f"\n[bold {color}]Status: {res.status.value.upper()}[/] (confirmed={res.confirmed}) [{res.duration_ms} ms]")
    console.print(f"  Input URL     : {res.input_url}")
    if res.inventory_url:
        console.print(f"  New Inventory : {res.inventory_url}")
    if res.vdp_url:
        console.print(f"  VDP URL       : {res.vdp_url}")
    if res.vehicle_title:
        console.print(f"  Vehicle       : {res.vehicle_title}")
    if res.confirmation_evidence:
        console.print("  Confirmation  :")
        for ev in res.confirmation_evidence:
            console.print(f"    - {ev}")
    if res.errors:
        console.print("  [red]Errors[/]        :")
        for err in res.errors:
            console.print(f"    - {err}")
    if res.screenshot_path:
        console.print(f"  Screenshot    : {res.screenshot_path}")

    if verbose and res.steps:
        table = Table(title="Pipeline Trace", show_lines=False)
        table.add_column("Step", style="cyan")
        table.add_column("OK", style="bold")
        table.add_column("Time (ms)", justify="right")
        table.add_column("Detail")
        for s in res.steps:
            table.add_row(s.step, "YES" if s.success else "NO", str(s.duration_ms), s.detail)
        console.print(table)


@app.command("submit")
def submit_command(
    url: str = typer.Argument(..., help="Dealership homepage URL"),
    first_name: str = typer.Option("Test", help="Customer first name"),
    last_name: str = typer.Option("Lead", help="Customer last name"),
    email: str = typer.Option("testlead.qa@mailinator.com", help="Test contact email"),
    phone: str = typer.Option("3125550199", help="Test contact phone number"),
    zip_code: str = typer.Option("60601", help="Test contact ZIP code"),
    comments: Optional[str] = typer.Option(None, help="Optional inquiry message"),
    headed: bool = typer.Option(False, "--headed", help="Show the browser window"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fill form without clicking Submit"),
    timeout_ms: int = typer.Option(25000, help="Navigation timeout in milliseconds"),
    screenshots_dir: Optional[str] = typer.Option(None, help="Directory to save final page screenshots"),
    output_json: Optional[Path] = typer.Option(None, help="Write JSON result to file"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Print detailed step trace"),
) -> None:
    """Run the 4-stage pipeline on a single dealership homepage URL."""
    contact = ContactInfo(
        first_name=first_name,
        last_name=last_name,
        email=email,
        phone=phone,
        zip_code=zip_code,
        **({"comments": comments} if comments else {}),
    )
    config = RunConfig(
        headless=not headed,
        dry_run=dry_run,
        timeout_ms=timeout_ms,
        screenshots_dir=screenshots_dir,
    )

    result = run_dealership_submission(url=url, contact=contact, config=config)
    _print_result(result, verbose=verbose)

    if output_json:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")

    if result.status == SubmissionStatus.FAILED:
        raise typer.Exit(code=1)


@app.command("batch")
def batch_command(
    urls_file: Path = typer.Argument(..., exists=True, help="Text file with one dealership homepage URL per line"),
    first_name: str = typer.Option("Test", help="Customer first name"),
    last_name: str = typer.Option("Lead", help="Customer last name"),
    email: str = typer.Option("testlead.qa@mailinator.com", help="Test contact email"),
    phone: str = typer.Option("3125550199", help="Test contact phone number"),
    zip_code: str = typer.Option("60601", help="Test contact ZIP code"),
    headed: bool = typer.Option(False, "--headed", help="Show the browser window"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fill forms without clicking Submit"),
    timeout_ms: int = typer.Option(25000, help="Navigation timeout in milliseconds"),
    screenshots_dir: Optional[str] = typer.Option(None, help="Directory to save final page screenshots"),
    output_json: Optional[Path] = typer.Option(None, help="Write JSON array of results to file"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Print per-site step traces"),
) -> None:
    """Run the pipeline across a list of dealership homepage URLs and summarize results."""
    lines = [
        line.strip()
        for line in urls_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not lines:
        console.print("[red]No URLs found in file.[/]")
        raise typer.Exit(code=1)

    contact = ContactInfo(
        first_name=first_name,
        last_name=last_name,
        email=email,
        phone=phone,
        zip_code=zip_code,
    )
    config = RunConfig(
        headless=not headed,
        dry_run=dry_run,
        timeout_ms=timeout_ms,
        screenshots_dir=screenshots_dir,
    )

    results: list[SubmissionResult] = []
    for idx, url in enumerate(lines, start=1):
        console.print(f"\n[bold][{idx}/{len(lines)}] Processing {url}...[/]")
        res = run_dealership_submission(url=url, contact=contact, config=config)
        results.append(res)
        _print_result(res, verbose=verbose)

    confirmed_count = sum(1 for r in results if r.confirmed)
    unconfirmed_count = sum(1 for r in results if r.status == SubmissionStatus.UNCONFIRMED_SUBMITTED)
    failed_count = sum(1 for r in results if r.status == SubmissionStatus.FAILED)

    summary = Table(title=f"Batch Summary ({confirmed_count}/{len(results)} Confirmed)")
    summary.add_column("#", justify="right")
    summary.add_column("URL")
    summary.add_column("Status")
    summary.add_column("Confirmed")
    summary.add_column("Reason / Evidence")
    for idx, r in enumerate(results, start=1):
        detail = (
            r.confirmation_evidence[0]
            if r.confirmation_evidence
            else (r.errors[0] if r.errors else (r.failure_reason.value if r.failure_reason else ""))
        )
        summary.add_row(str(idx), r.input_url, r.status.value, str(r.confirmed), detail[:80])
    console.print("\n")
    console.print(summary)
    console.print(
        f"Confirmed: {confirmed_count} | Unconfirmed Submitted: {unconfirmed_count} | Failed: {failed_count}"
    )

    if output_json:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        payload = [r.model_dump(mode="json") for r in results]
        output_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")


if __name__ == "__main__":
    app()
