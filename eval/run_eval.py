"""Minimal evaluation scaffold.

Runs the full pipeline over eval/cases.json and reports three things:

1. precision@5 against the expected fund set per case (and overall).
2. The per-field "unknown" rate across extracted profiles.
3. The distribution of gate exclusion reasons.

(2) and (3) exist to answer the question that precision alone hides: are the
gates doing real work, or is everything passing because the profiles are mostly
unknowns? If the unknown rate is high and almost nothing is excluded, the
shortlist is being produced on thin evidence and the numbers should be trusted
less. This is a scaffold, not a benchmark — expand the cases for real use.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

# Allow running as `python eval/run_eval.py` from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from extract import extract_profile  # noqa: E402
from funds import SeedFileRepository  # noqa: E402
from ingest import ingest  # noqa: E402
from match import match_funds  # noqa: E402
from schema import CompanyProfile  # noqa: E402

CASES_PATH = Path(__file__).parent / "cases.json"
TOP_N = 5

# Profile fields tracked for the unknown-rate report.
SCALAR_FIELDS = ["company_name", "industry", "business_model"]
LIST_FIELDS = [
    "sub_industries",
    "locations",
    "products_services",
    "customer_types",
    "recurring_revenue_signals",
    "size_signals",
]


def _is_unknown(profile: CompanyProfile, field: str) -> bool:
    value = getattr(profile, field)
    if value is None:
        return True
    if isinstance(value, list):
        return len(value) == 0
    if isinstance(value, str):
        return value.strip() == ""
    return False


def precision_at_k(predicted: list[str], expected: list[str], k: int = TOP_N) -> float:
    """Fraction of the top-k predictions that are in the expected set."""
    top = predicted[:k]
    if not top:
        return 0.0
    expected_set = set(expected)
    hits = sum(1 for name in top if name in expected_set)
    return hits / len(top)


def main() -> int:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    repo = SeedFileRepository()

    unknown_counts: Counter[str] = Counter()
    exclusion_reasons: Counter[str] = Counter()
    precisions: list[float] = []
    profiles_seen = 0

    for case in cases:
        url = case["url"]
        expected = case.get("expected_fund_names", [])
        print(f"\n=== {url} ===")

        ingest_result = ingest(url)
        profile = extract_profile(ingest_result)
        profiles_seen += 1

        for field in SCALAR_FIELDS + LIST_FIELDS:
            if _is_unknown(profile, field):
                unknown_counts[field] += 1

        matches, excluded = match_funds(profile, repo.get_all())
        for ex in excluded:
            exclusion_reasons[_reason_bucket(ex.exclusion_reason)] += 1

        predicted = [m.fund_name for m in matches]
        p = precision_at_k(predicted, expected)
        precisions.append(p)
        print(f"  predicted top {TOP_N}: {predicted[:TOP_N]}")
        print(f"  expected:           {expected}")
        print(f"  precision@{TOP_N}: {p:.2f}")
        if ingest_result.low_content:
            print("  [low_content] site yielded little text — treat result with caution")

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    mean_p = sum(precisions) / len(precisions) if precisions else 0.0
    print(f"mean precision@{TOP_N}: {mean_p:.2f} over {len(precisions)} cases")

    print("\nPer-field UNKNOWN rate across extracted profiles:")
    for field in SCALAR_FIELDS + LIST_FIELDS:
        rate = unknown_counts[field] / profiles_seen if profiles_seen else 0.0
        print(f"  {field:28s} {rate:5.0%} ({unknown_counts[field]}/{profiles_seen})")

    print("\nGate exclusion reason distribution:")
    if not exclusion_reasons:
        print("  (no funds excluded — gates may be passing everything on unknowns)")
    for bucket, count in exclusion_reasons.most_common():
        print(f"  {bucket:18s} {count}")

    return 0


def _reason_bucket(reason: str) -> str:
    """Collapse a free-text exclusion reason into a coarse gate bucket."""
    low = reason.lower()
    if "north america" in low or "region" in low:
        return "geography"
    if "ebitda" in low or "size" in low or "micro" in low:
        return "size"
    if "software" in low or "distribution" in low or "sector" in low:
        return "sector"
    return "other"


if __name__ == "__main__":
    raise SystemExit(main())
