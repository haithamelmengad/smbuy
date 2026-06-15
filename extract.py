"""Company profile extraction: one schema-enforced LLM call.

Turns the cleaned website text into a CompanyProfile. The model acts as an
M&A research analyst, uses only the supplied text, leaves unsupported fields
empty/null, attaches short evidence quotes with their source URL, and is
explicitly told not to infer revenue or EBITDA.
"""

from __future__ import annotations

from ingest import IngestResult
from llm import complete_schema
from schema import CompanyProfile

SYSTEM_PROMPT = """\
You are a meticulous M&A research analyst building a company profile from a \
target company's own website text.

Rules:
- Use ONLY the provided text. Do not use outside knowledge or guess.
- If a field is not supported by the text, leave it null or an empty list.
- For every non-trivial claim, include a short verbatim evidence quote with the \
source_url of the page it came from.
- Capture firm SIZE only as observable signals (e.g. "operates 4 locations", \
"team of 50+", "serving customers since 1998", "national fleet"). \
NEVER infer, estimate, or state a revenue or EBITDA figure. There is no field \
for revenue or EBITDA and you must not put one in size_signals either.
- business_model should be a short phrase (e.g. "B2B recurring services", \
"product manufacturing", "project-based contracting").
- Set extraction_confidence between 0 and 1 reflecting how much signal the \
text actually contained.\
"""


def extract_profile(ingest_result: IngestResult) -> CompanyProfile:
    """Run the single extraction call and return a CompanyProfile.

    If there is essentially no text (e.g. an unreachable site), skip the LLM
    call and return an empty profile so the rest of the pipeline still runs.
    """
    if not ingest_result.text.strip():
        return CompanyProfile(extraction_confidence=0.0)

    user_prompt = (
        f"Source URL: {ingest_result.url}\n"
        f"Pages fetched: {', '.join(ingest_result.fetched_urls)}\n\n"
        "Website text follows. Build the company profile from it.\n\n"
        f"---\n{ingest_result.text}\n---"
    )

    return complete_schema(
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema_model=CompanyProfile,
        temperature=0.0,
    )
