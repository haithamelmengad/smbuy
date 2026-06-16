# smbuy

A lean Python CLI prototype. Give it an SMB's website URL; it returns a ranked
shortlist of lower-middle-market private equity funds that could be plausible
buyers, with reasons, gaps, and a one-line outreach angle for each.

It reads **one source** (the company website) at **one moment**. It does not
crawl the web, and in v1 it does not learn — but it logs every run so quality
work is possible later.

---

## Setup

```bash
git clone https://github.com/haithamelmengad/smbuy.git
cd smbuy

python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Provide your OpenAI key (see .env.example). The key is read from the
# environment and never written to disk by the tool.
export OPENAI_API_KEY=sk-...            # required — bring your own key
export SMB_PE_MATCHER_MODEL=gpt-4o      # optional; model name is never hardcoded
```

> **No key is bundled.** You supply your own `OPENAI_API_KEY`. `.env` and the
> local config directory are git-ignored so secrets never end up in the repo.

## Run

```bash
python main.py https://some-smb-company.com
python main.py https://some-smb-company.com --json
```

Human-readable text goes to stdout by default; `--json` emits a machine-readable
object. A `low_content` warning is surfaced when the site yields too little text
to trust the result.

Every run appends a record to `runs/runs.jsonl` (also git-ignored).

## What a run looks like

Running it against a commercial HVAC/plumbing services company:

```text
$ python main.py "https://www.enervise.com"

⠹ [████████████░░░░░░░] 58%  Extracting company profile (LLM)…     ← live progress (stderr)

======================================================================
COMPANY PROFILE
======================================================================
Name:            Enervise
Industry:        HVAC and Plumbing
Sub-industries:  Commercial HVAC, Plumbing Services, Building Automation
Locations:       Ohio, Kentucky, Indiana, West Virginia
Business model:  B2B recurring services
Products/svcs:   HVAC Maintenance, Mechanical HVAC/R Services, Plumbing Services,
                 Building Automation Controls, Energy Solutions
Customers:       Healthcare, Education, Industrial, Commercial Office Buildings
Size signals:    team of 120 employees, serving customers since 1985,
                 operates multiple locations
Confidence:      0.90

======================================================================
TOP 5 FUND MATCHES
======================================================================

1. Huron Capital  [STRONG]
   + Sectors cover facilities/mechanical services, matching Enervise directly.
   + Portfolio includes Pueblo Mechanical & Controls — a close add-on analog.
   + Multi-state Midwest footprint is positively compatible with the mandate.
   ? No confirmation Enervise is independently owned vs. already PE-backed.
   -> Position Enervise as a platform extension of an existing HVAC thesis.

2. Soundcore Capital Partners  [STRONG]
   + Buy-and-build focus on fragmented facilities/mechanical services fits.
   + Add-on-heavy model suits a multi-location services consolidation.
   ? EBITDA scale relative to the fund's range is unconfirmed.
   -> Pitch as an anchor or add-on in a facilities-services roll-up.

3. Blue Point Capital Partners  [PLAUSIBLE]
   + Industrial/mechanical services overlap with operational value-creation.
   ? No named HVAC analog in the provided portfolio examples.
   -> Explore operational synergies across mechanical services.

4. Gridiron Capital  [PLAUSIBLE]
   + B2B services and founder/family-owned focus align with the profile.
   ? Sector overlap is adjacent, not a direct services-roll-up thesis.
   -> Frame around a founder-transition narrative.

5. NewSpring Capital  [WEAK]
   + Generalist B2B services mandate technically covers the target.
   ? No facilities/mechanical-services specialization or analog.
   -> Only if a broader services thesis is in play.

----------------------------------------------------------------------
EXCLUDED BY GATES (0)
----------------------------------------------------------------------
(No fund presented a clear geography, sector, or size contradiction —
 gates fail open, so borderline cases pass to the ranker by design.)

(run_id: b3570ee0460e423ba7d6bc1193469cf1)
```

> Illustrative output. Tiers, reasons, and ordering are produced by the LLM
> ranker over the fund seed and will vary with the model and the live site.
> `funds.json` is an illustrative seed (see below) — validate before real use.

### JavaScript-heavy / client-side-rendered (SPA) sites

A plain fetch only sees the server's initial HTML. A React/Vue/Angular site ships
a near-empty shell and builds the page in the browser, so the fetch returns
almost no text (this is what `low_content` flags). To read those sites the tool
can fall back to a **headless browser** that runs the page's JavaScript.

This is an **optional** capability — install it only if you need it:

```bash
pip install -r requirements-render.txt
playwright install chromium        # one-time browser download
```

Then control it with `--render`:

```bash
python main.py https://spa-company.com               # auto (default)
python main.py https://spa-company.com --render force # render every page
python main.py https://spa-company.com --render off   # plain fetch only
```

- **`auto`** (default): fetch with `requests` first; if a page comes back thin,
  re-fetch *that page* with the headless browser. Cheap when possible, robust
  when needed.
- **`force`**: render every page (slower; use for sites that are SPA throughout).
- **`off`**: never render — the original lightweight behavior.

If Playwright isn't installed, `auto`/`force` degrade gracefully to plain fetch
and print a note telling you how to enable rendering. The run log records
`rendered_urls` so you can see when JS rendering was actually needed.

## Evaluate

```bash
python eval/run_eval.py
```

Reports precision@5 against the expected funds in `eval/cases.json`, **plus** the
per-field unknown rate and the distribution of gate exclusion reasons — so you
can see whether the gates are doing real work or everything is passing through on
unknowns. (The sample cases use placeholder URLs; swap in real ones.)

---

## Files

| File | Role |
|------|------|
| `ingest.py` | Fetch homepage + up to ~5 high-signal internal pages; clean and cap text; flag `low_content`; headless-render fallback for SPA sites. |
| `render.py` | Optional Playwright headless renderer for client-side-rendered sites. |
| `extract.py` | One schema-enforced LLM call → `CompanyProfile`. |
| `schema.py` | Pydantic models (profile, fund, match, exclusion). |
| `funds.py` | `FundRepository` interface + `SeedFileRepository`. |
| `funds.json` | Illustrative seed of ~15 real LMM PE firms. |
| `match.py` | Stage 1 fail-open gates + Stage 2 LLM ranking + tier cap. |
| `llm.py` | Thin, swappable LLM wrapper (OpenAI default, model from env). |
| `log.py` | Append one JSON record per run to `runs/runs.jsonl`. |
| `progress.py` | Animated stderr progress bar for long runs (rendering + LLM calls). |
| `main.py` | CLI: ingest → extract → match → log → print. |
| `eval/` | `cases.json` + `run_eval.py` (precision@5, unknown rate, exclusion mix). |
