"""CLI entry point: ingest -> extract -> match -> log -> print.

Usage:
    python main.py https://example-company.com
    python main.py https://example-company.com --json
"""

from __future__ import annotations

import argparse
import json
import sys

from extract import extract_profile
from funds import SeedFileRepository
from ingest import ingest
from log import log_run
from match import match_funds
from progress import ProgressBar
from schema import CompanyProfile, ExcludedFund, FundMatch

TOP_N = 5


def _friendly_error(exc: Exception) -> str:
    """Turn a provider exception into a short, actionable message."""
    name = type(exc).__name__
    text = str(exc)
    if "insufficient_quota" in text or name == "RateLimitError":
        return (
            "the OpenAI account/key is out of quota or rate-limited "
            "(HTTP 429). Add billing credit or check your plan, then retry. "
            f"[{name}]"
        )
    if name == "AuthenticationError" or "invalid_api_key" in text:
        return f"the API key was rejected. Check OPENAI_API_KEY. [{name}]"
    return f"{name}: {text}"


def _print_profile(profile: CompanyProfile) -> None:
    print("=" * 70)
    print("COMPANY PROFILE")
    print("=" * 70)
    print(f"Name:            {profile.company_name or '(unknown)'}")
    print(f"Industry:        {profile.industry or '(unknown)'}")
    if profile.sub_industries:
        print(f"Sub-industries:  {', '.join(profile.sub_industries)}")
    if profile.locations:
        print(f"Locations:       {', '.join(profile.locations)}")
    if profile.business_model:
        print(f"Business model:  {profile.business_model}")
    if profile.products_services:
        print(f"Products/svcs:   {', '.join(profile.products_services)}")
    if profile.customer_types:
        print(f"Customers:       {', '.join(profile.customer_types)}")
    if profile.recurring_revenue_signals:
        print(f"Recurring rev:   {', '.join(profile.recurring_revenue_signals)}")
    if profile.size_signals:
        print(f"Size signals:    {', '.join(profile.size_signals)}")
    print(f"Confidence:      {profile.extraction_confidence:.2f}")
    print()


def _print_matches(matches: list[FundMatch], excluded: list[ExcludedFund]) -> None:
    print("=" * 70)
    print(f"TOP {TOP_N} FUND MATCHES")
    print("=" * 70)
    if not matches:
        print("No funds survived the gates. See exclusions below.")
    for i, match in enumerate(matches[:TOP_N], start=1):
        print(f"\n{i}. {match.fund_name}  [{match.fit_tier.upper()}]")
        for reason in match.reasons:
            print(f"   + {reason}")
        for gap in match.gaps:
            print(f"   ? {gap}")
        if match.outreach_angle:
            print(f"   -> {match.outreach_angle}")

    print("\n" + "-" * 70)
    print(f"EXCLUDED BY GATES ({len(excluded)})")
    print("-" * 70)
    for ex in excluded:
        print(f"   x {ex.fund_name}: {ex.exclusion_reason}")
    print()


def run(url: str, as_json: bool, render_mode: str) -> int:
    """Execute the full pipeline for one URL."""
    # Progress is disabled in --json mode so machine output stays clean. It is
    # driven across known phases; ingest reports real per-page movement (the
    # 0-55% band), the two LLM calls hold while the spinner animates.
    bar = ProgressBar(enabled=not as_json)
    bar.start()

    def ingest_progress(fraction: float, label: str) -> None:
        bar.update(fraction * 0.55, label)

    try:
        bar.update(0.0, "Starting…")
        ingest_result = ingest(
            url, render_mode=render_mode, on_progress=ingest_progress
        )

        bar.update(0.58, "Extracting company profile (LLM)…")
        profile = extract_profile(ingest_result)

        bar.update(0.80, "Ranking fund matches (LLM)…")
        matches, excluded = match_funds(profile, SeedFileRepository().get_all())

        bar.update(0.97, "Logging run…")
        run_id = log_run(
            url=ingest_result.url,
            fetched_urls=ingest_result.fetched_urls,
            profile=profile,
            matches=matches,
            excluded=excluded,
            low_content=ingest_result.low_content,
            rendered_urls=ingest_result.rendered_urls,
        )
        bar.update(1.0, "Done")
    finally:
        bar.stop(clear=True)

    if as_json:
        output = {
            "run_id": run_id,
            "url": ingest_result.url,
            "fetched_urls": ingest_result.fetched_urls,
            "rendered_urls": ingest_result.rendered_urls,
            "render_note": ingest_result.render_note,
            "low_content": ingest_result.low_content,
            "profile": profile.model_dump(),
            "matches": [m.model_dump() for m in matches[:TOP_N]],
            "excluded": [e.model_dump() for e in excluded],
        }
        print(json.dumps(output, indent=2))
    else:
        if ingest_result.render_note:
            print(f"NOTE: {ingest_result.render_note}\n")
        if ingest_result.rendered_urls:
            print(
                f"(headless rendering used for {len(ingest_result.rendered_urls)} "
                "page(s) — JS-heavy/client-side-rendered site)\n"
            )
        if ingest_result.low_content:
            print(
                "WARNING: low_content — the site yielded very little usable text; "
                "the profile and matches may be unreliable.\n"
            )
        _print_profile(profile)
        _print_matches(matches, excluded)
        print(f"(run_id: {run_id})")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="smbuy",
        description="Match an SMB website to plausible lower-middle-market PE buyers.",
    )
    parser.add_argument("url", help="The SMB website URL to analyze.")
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON instead of text."
    )
    parser.add_argument(
        "--render",
        choices=["auto", "force", "off"],
        default="auto",
        help=(
            "Headless-browser handling for JS-heavy / client-side-rendered sites: "
            "'auto' (default) renders only pages that come back thin; 'force' "
            "renders every page; 'off' uses plain fetch only. 'auto'/'force' need "
            "Playwright installed (see requirements-render.txt)."
        ),
    )
    args = parser.parse_args()

    try:
        return run(args.url, args.json, args.render)
    except RuntimeError as exc:
        # Config/environment problems (missing key, missing dep).
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - top-level CLI guard
        # LLM/provider errors (quota, rate limit, auth, transient API faults)
        # should fail with a clear one-line message, not a stack trace.
        print(f"LLM request failed: {_friendly_error(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
