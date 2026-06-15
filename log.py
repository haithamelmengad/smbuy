"""Minimal run logging — instrumentation only, no learning.

Appends one JSON record per run to runs/runs.jsonl. This is the single piece of
"improves over time" that belongs in v1: it is cheap and makes later quality
work possible. It does NOT capture feedback or train anything; the feedback
field is reserved and left empty by design.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from schema import CompanyProfile, ExcludedFund, FundMatch

RUNS_DIR = Path(__file__).parent / "runs"
RUNS_FILE = RUNS_DIR / "runs.jsonl"


def log_run(
    url: str,
    fetched_urls: list[str],
    profile: CompanyProfile,
    matches: list[FundMatch],
    excluded: list[ExcludedFund],
    low_content: bool,
    rendered_urls: list[str] | None = None,
) -> str:
    """Append one run record and return its run_id."""
    RUNS_DIR.mkdir(exist_ok=True)
    run_id = uuid.uuid4().hex

    record = {
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "url": url,
        "fetched_urls": fetched_urls,
        # Pages whose text came from the headless browser (CSR fallback), so the
        # instrumentation shows when JS rendering was actually needed.
        "rendered_urls": rendered_urls or [],
        "profile": profile.model_dump(),
        "matches": [m.model_dump() for m in matches],
        "excluded": [e.model_dump() for e in excluded],
        "low_content": low_content,
        # Reserved for a future feedback loop. v1 only logs; it never acts.
        "feedback": None,
    }

    with RUNS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")

    return run_id
