"""Pydantic schemas shared across the pipeline.

These models are the contract between stages: ingest -> extract -> match -> log.
The CompanyProfile deliberately has no revenue or EBITDA field; firm size is
captured only as observable, sourced signals so the tool never asserts a
financial figure about the target as fact.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Evidence(BaseModel):
    """A short supporting quote with the page it came from."""

    quote: str = Field(description="A short verbatim quote from the website text.")
    source_url: str = Field(description="The page URL the quote was taken from.")


class CompanyProfile(BaseModel):
    """Structured profile of the target SMB, extracted from website text only."""

    company_name: Optional[str] = None
    industry: Optional[str] = None
    sub_industries: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    products_services: list[str] = Field(default_factory=list)
    customer_types: list[str] = Field(default_factory=list)
    business_model: Optional[str] = None
    recurring_revenue_signals: list[str] = Field(default_factory=list)
    # Observable size cues only (headcount hints, number of locations, fleet
    # size, "founded in", named large clients). Never a revenue/EBITDA figure.
    size_signals: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    extraction_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Model's confidence in the overall extraction, 0-1.",
    )


class FundProfile(BaseModel):
    """A PE fund's investment mandate, loaded from the seed file."""

    name: str
    website: Optional[str] = None
    sectors: list[str] = Field(default_factory=list)
    geographies: list[str] = Field(default_factory=list)
    # EBITDA bounds in USD millions. None means "not confident / unknown" and
    # is treated as non-gating by the size gate (fail open).
    ebitda_min: Optional[float] = None
    ebitda_max: Optional[float] = None
    business_models: list[str] = Field(default_factory=list)
    thesis_keywords: list[str] = Field(default_factory=list)
    portfolio_examples: list[str] = Field(default_factory=list)
    source_note: Optional[str] = None


class FundMatch(BaseModel):
    """A gate-passing fund, ranked and justified by the LLM."""

    fund_name: str
    fit_tier: Literal["strong", "plausible", "weak"]
    reasons: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    outreach_angle: Optional[str] = None


class ExcludedFund(BaseModel):
    """A fund removed by a Stage 1 hard gate, with the reason."""

    fund_name: str
    exclusion_reason: str
