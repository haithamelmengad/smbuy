"""Two-stage matching: deterministic hard gates, then an LLM ranking pass.

Stage 1 applies fail-open hard gates. A gate excludes a fund ONLY on positive
evidence of clear incompatibility. Absent or ambiguous data NEVER excludes; it
becomes a gap the ranker sees. The governing belief: for a human-reviewed
shortlist, a false exclusion (a real buyer silently dropped) is worse than a
false inclusion (a weak fund the analyst can dismiss in seconds).

Stage 2 sends only the gate-passing funds to one LLM call for ranking,
tiering, reasons, gaps, and an outreach angle. A deterministic tier cap then
keeps uncertainty visible: a fund whose size AND geography could not both be
positively confirmed cannot be labeled "strong".
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from llm import complete_json
from schema import CompanyProfile, ExcludedFund, FundMatch, FundProfile

# --- Geography vocabulary --------------------------------------------------

NORTH_AMERICAN_TERMS = {
    "north america",
    "united states",
    "usa",
    "u.s.",
    "us",
    "canada",
    "mexico",
    "north american",
}

# Coarse non-North-American region cues used only to detect a CLEAR contradiction.
NON_NA_REGIONS = {
    "europe",
    "european",
    "uk",
    "united kingdom",
    "england",
    "germany",
    "france",
    "spain",
    "italy",
    "asia",
    "china",
    "india",
    "japan",
    "australia",
    "africa",
    "south america",
    "brazil",
    "middle east",
    "singapore",
    "dubai",
}

US_STATE_HINTS = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
    "maine", "maryland", "massachusetts", "michigan", "minnesota",
    "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york", "north carolina",
    "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania",
    "rhode island", "south carolina", "south dakota", "tennessee", "texas",
    "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming",
}

# --- Sector vocabulary -----------------------------------------------------

# Each "macro category" lists cues. We exclude ONLY when the company sits
# cleanly in one macro category and the fund covers a DIFFERENT, mutually
# exclusive macro category — never on mere string mismatch. Adjacent or
# synonymous labels are intentionally left to Stage 2.
PURE_SOFTWARE_CUES = {"software", "saas", "b2b software", "application software", "platform software"}
PHYSICAL_ONLY_CUES = {"distribution", "physical distribution", "wholesale", "logistics distribution"}


@dataclass
class GateOutcome:
    """Per-fund result of Stage 1, including which dimensions were confirmed."""

    passed: bool
    reason: str | None = None
    geography_confirmed: bool = False
    size_confirmed: bool = False
    sector_confirmed: bool = False


def _lower_set(values: list[str]) -> set[str]:
    return {v.strip().lower() for v in values if v and v.strip()}


def _company_location_text(profile: CompanyProfile) -> str:
    return " ".join(profile.locations).lower()


def _geography_gate(profile: CompanyProfile, fund: FundProfile) -> tuple[bool, bool, str | None]:
    """Return (passed, confirmed, reason).

    Excludes only a single-location, clearly non-North-American company against
    a strictly North American fund. Unknown company location never gates.
    """
    fund_geo = _lower_set(fund.geographies)
    fund_is_strictly_na = bool(fund_geo) and fund_geo.issubset(NORTH_AMERICAN_TERMS)

    loc_text = _company_location_text(profile)
    if not loc_text.strip():
        # Unknown location: cannot confirm, cannot exclude.
        return True, False, None

    has_na = (
        any(term in loc_text for term in NORTH_AMERICAN_TERMS)
        or any(state in loc_text for state in US_STATE_HINTS)
    )
    has_non_na = any(region in loc_text for region in NON_NA_REGIONS)

    if has_na:
        # Positively in North America -> confirmed against any NA-inclusive fund.
        fund_covers_na = bool(fund_geo & NORTH_AMERICAN_TERMS) or not fund_geo
        return True, fund_covers_na, None

    # No NA cue present. Only a CLEAR non-NA signal against a strictly-NA fund excludes.
    if has_non_na and fund_is_strictly_na:
        return (
            False,
            False,
            "Company appears single-region outside North America; fund invests only in North America.",
        )

    return True, False, None


def _size_gate(profile: CompanyProfile, fund: FundProfile) -> tuple[bool, bool, str | None]:
    """Return (passed, confirmed, reason).

    Judged only from observable size_signals, and only an order-of-magnitude
    mismatch excludes. If the fund has no EBITDA floor, size never gates it.
    """
    if fund.ebitda_min is None:
        return True, False, None

    signals = " ".join(profile.size_signals).lower()
    if not signals.strip():
        return True, False, None

    # Detect a visibly tiny operation against a real EBITDA floor.
    tiny_cues = (
        "sole proprietor", "one-person", "1-person", "two-person", "three-person",
        "just me", "family of two", "handful of", "side business", "home-based",
        "solo ", "freelance",
    )
    is_tiny = any(cue in signals for cue in tiny_cues)

    if is_tiny and fund.ebitda_min >= 1.0:
        return (
            False,
            False,
            f"Size signals indicate a micro-operation; fund's EBITDA floor (~${fund.ebitda_min}M) is an order of magnitude higher.",
        )

    # Positive, non-tiny scale cues let us mark size as confirmed-compatible.
    scale_cues = (
        "locations", "offices", "facilities", "employees", "team of", "staff of",
        "nationwide", "national", "fleet", "plants", "branches", "headcount",
    )
    confirmed = any(cue in signals for cue in scale_cues)
    return True, confirmed, None


def _sector_gate(profile: CompanyProfile, fund: FundProfile) -> tuple[bool, bool, str | None]:
    """Return (passed, confirmed, reason).

    Excludes only on a clear macro-category contradiction (e.g. a pure-software
    company against a physical-distribution-only fund). Adjacent/synonymous
    labels pass to Stage 2. Sector "confirmed" means a shared term/keyword.
    """
    company_terms = _lower_set(
        [profile.industry or ""] + profile.sub_industries + profile.products_services
    )
    company_terms |= _lower_set([profile.business_model or ""])
    fund_terms = _lower_set(fund.sectors + fund.thesis_keywords + fund.business_models)

    if not company_terms:
        return True, False, None

    company_is_pure_software = bool(company_terms & PURE_SOFTWARE_CUES) and not (
        company_terms & {"manufacturing", "distribution", "field services", "construction", "logistics"}
    )
    fund_is_physical_only = bool(fund_terms & PHYSICAL_ONLY_CUES) and not (
        fund_terms & {"software", "saas", "technology", "technology-enabled services"}
    )

    if company_is_pure_software and fund_is_physical_only:
        return (
            False,
            False,
            "Company is pure software; fund invests only in physical distribution.",
        )

    # Confirmed if there is any shared or overlapping sector/keyword token.
    confirmed = bool(company_terms & fund_terms) or any(
        any(ct in ft or ft in ct for ft in fund_terms) for ct in company_terms if len(ct) > 3
    )
    return True, confirmed, None


def apply_gates(profile: CompanyProfile, fund: FundProfile) -> GateOutcome:
    """Run all three fail-open gates for a single fund."""
    geo_pass, geo_conf, geo_reason = _geography_gate(profile, fund)
    if not geo_pass:
        return GateOutcome(passed=False, reason=geo_reason)

    size_pass, size_conf, size_reason = _size_gate(profile, fund)
    if not size_pass:
        return GateOutcome(passed=False, reason=size_reason)

    sec_pass, sec_conf, sec_reason = _sector_gate(profile, fund)
    if not sec_pass:
        return GateOutcome(passed=False, reason=sec_reason)

    return GateOutcome(
        passed=True,
        geography_confirmed=geo_conf,
        size_confirmed=size_conf,
        sector_confirmed=sec_conf,
    )


# --- Stage 2: LLM ranking --------------------------------------------------

RANK_SYSTEM_PROMPT = """\
You are an M&A research analyst ranking which private equity funds are the most \
plausible BUYERS for a target company.

Hard rules:
- Choose ONLY from the funds supplied to you. Never invent or recall other funds.
- Reason only over the fields provided. You MAY apply general knowledge to judge \
SIMILARITY between those fields — e.g. that two sector labels are adjacent \
("facilities maintenance" vs "building services") or that two business models are \
alike. You must NOT import external FACTS about either party: no fund AUM, \
fundraising, specific deals, financials, or ownership that is not in the fund \
record, and no revenue or EBITDA for the company. If a fact is not in the data \
given to you, treat it as unknown.
- For each fund return: fit_tier ("strong" | "plausible" | "weak"), 2-4 short \
reasons, gaps (explicitly list unknown/unconfirmed fields that matter), and a \
one-line outreach_angle.
- Prefer funds whose portfolio_examples resemble the target (add-on or platform \
fit) when such examples are present.
- Be honest about uncertainty: when key fields are unknown, say so in gaps.

Tier rubric (apply consistently):
- "strong": the fund's sectors/business_models clearly cover the target AND at \
least one of the target's size or geography is positively compatible with the \
fund's mandate. A portfolio_example resembling the target strengthens this. No \
disqualifying gaps.
- "plausible": real but partial fit — sector overlap is adjacent rather than \
direct, OR the fit looks good but key fields (size, geography) are unconfirmed, \
OR there is no clear portfolio analog. This is the DEFAULT whenever genuine fit \
coexists with meaningful unknowns.
- "weak": only loose or tangential overlap. Nothing hard-excluded the fund, but \
its stated sectors/business_models do not really cover the target — it merely \
survived filtering rather than genuinely fitting.
- When uncertain between two tiers, choose the LOWER one and record why in gaps.

Return JSON: {"matches": [{"fund_name", "fit_tier", "reasons":[], "gaps":[], \
"outreach_angle"}]}\
"""


def _rank_with_llm(
    profile: CompanyProfile, funds: list[FundProfile]
) -> list[FundMatch]:
    """One LLM call ranking the gate-passing funds. Returns FundMatch list."""
    if not funds:
        return []

    payload = {
        "company_profile": profile.model_dump(),
        "candidate_funds": [f.model_dump() for f in funds],
    }
    user_prompt = (
        "Rank these candidate funds as potential buyers of the company.\n\n"
        + json.dumps(payload, indent=2)
    )

    result = complete_json(RANK_SYSTEM_PROMPT, user_prompt, temperature=0.0)
    raw_matches = result.get("matches", []) if isinstance(result, dict) else []

    allowed = {f.name for f in funds}
    matches: list[FundMatch] = []
    for item in raw_matches:
        name = item.get("fund_name")
        if name not in allowed:
            # Never surface a fund the model wasn't given.
            continue
        try:
            matches.append(FundMatch.model_validate(item))
        except Exception:
            continue
    return matches


def _apply_tier_cap(
    matches: list[FundMatch], outcomes: dict[str, GateOutcome]
) -> list[FundMatch]:
    """Cap fit_tier below 'strong' when size AND geography are both unconfirmed.

    'strong' requires sector fit plus at least one of size or geography being
    positively confirmed. This keeps uncertainty from being laundered into a
    confident label.
    """
    capped: list[FundMatch] = []
    for match in matches:
        outcome = outcomes.get(match.fund_name)
        if match.fit_tier == "strong" and outcome is not None:
            confirmed_any = outcome.size_confirmed or outcome.geography_confirmed
            if not confirmed_any or not outcome.sector_confirmed:
                match = match.model_copy(update={"fit_tier": "plausible"})
                note = (
                    "Capped to plausible: neither size nor geography could be "
                    "positively confirmed against this fund."
                )
                if note not in match.gaps:
                    match.gaps = [*match.gaps, note]
        capped.append(match)
    return capped


_TIER_ORDER = {"strong": 0, "plausible": 1, "weak": 2}


def match_funds(
    profile: CompanyProfile, funds: list[FundProfile]
) -> tuple[list[FundMatch], list[ExcludedFund]]:
    """Run both stages. Return (ranked survivors, excluded funds with reasons)."""
    survivors: list[FundProfile] = []
    excluded: list[ExcludedFund] = []
    outcomes: dict[str, GateOutcome] = {}

    for fund in funds:
        outcome = apply_gates(profile, fund)
        if outcome.passed:
            survivors.append(fund)
            outcomes[fund.name] = outcome
        else:
            excluded.append(
                ExcludedFund(
                    fund_name=fund.name,
                    exclusion_reason=outcome.reason or "Excluded by hard gate.",
                )
            )

    matches = _rank_with_llm(profile, survivors)
    matches = _apply_tier_cap(matches, outcomes)
    matches.sort(key=lambda m: _TIER_ORDER.get(m.fit_tier, 3))
    return matches, excluded
