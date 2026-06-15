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

## Design rationale

**Where the LLM is used — and where it is not.** The LLM does exactly two jobs:
(a) extract a structured `CompanyProfile` from website text, and (b) rank and
justify a *pre-filtered* set of funds. It is never asked to list funds from
memory. **All** fund candidates come from `funds.json` behind a swappable
repository interface, and the ranker is given only the funds that pass the gates.
This is what stops the model from hallucinating plausible-sounding firms that
don't exist or don't have the mandate claimed.

**Why matching is gated deterministically, then ranked by the LLM.** Hard
compatibility facts (a fund that only invests in North America vs. a company that
is clearly European; a real EBITDA floor vs. a visibly three-person shop) are
cheap, deterministic, and not a judgment call — so they run in code. What's left
is genuine judgment (how well does this services roll-up fit that buy-and-build
thesis?), which is where the LLM adds value. Code for facts, model for judgment.

**The fail-open gate rule.** A gate excludes a fund **only on positive evidence
of clear incompatibility**. Absent or ambiguous data never excludes — it is
recorded as a gap the ranker sees. A gate also cannot fire when the field that
would discriminate is itself missing (unknown company location → geography
doesn't gate; a fund with no EBITDA floor → size doesn't gate it). The reasoning:
this shortlist is reviewed by a human analyst. A **false exclusion** silently
drops a real buyer and the analyst never knows to look. A **false inclusion**
costs a few seconds to dismiss. The asymmetry favors letting borderline cases
through and letting the ranker (and the human) weigh them.

**The tier cap, and why uncertainty stays visible.** A fund that survives only
because size and geography went *unconfirmed* must not be labeled "strong."
`strong` requires sector fit **plus** at least one of size or geography
positively confirmed; otherwise the tier is capped at `plausible` and a note is
added to its gaps. Without this, uncertainty gets laundered into a confident
label — the exact failure mode the gates are meant to avoid.

**Why no vector DB or agent in v1.** The fund universe here is ~15 firms; a
deterministic gate plus one ranking call is faster, cheaper, and far easier to
debug than embeddings or an agent loop. Vectors earn their keep when the universe
grows to the hundreds (see the production path). Adding them now would be
over-engineering.

**A note on `funds.json`.** It is an **illustrative seed** of real, well-known
LMM firms. Sectors and geographies reflect public positioning; thesis keywords
and portfolio examples are filled where we're confident. **The mandate details —
especially the EBITDA ranges — are approximate**, and several are intentionally
left `null` rather than guessed. They must be validated, or replaced with a
licensed feed, before any real use. The tool never states a revenue or EBITDA
figure for the *target* company as fact, and the profile schema has no field for
one.

---

## Production path

In order of what to build first:

1. **Company-side enrichment.** The website is weakest on exactly two fields that
   matter most: **size proxies** and **ownership / PE-owned status**. Ownership is
   a genuine blind spot — a homepage will not tell you a company is already
   PE-owned, and shortlisting an already-owned target wastes everyone's time.
   Enrich the `CompanyProfile` from a firmographic provider before matching. The
   profile is already the gates' input, so this slots in without new seams — which
   is why it is deliberately **not** pre-built in v1.

2. **A feedback loop.** Analyst judgments on each shortlist (accepted / rejected,
   already-owned, wrong sector, actually contacted) accumulate as labels that
   eventually feed the ranker and tune the gate thresholds. **v1 only logs the
   raw data** (`runs/runs.jsonl`, with a reserved `feedback` field) — it does not
   yet capture judgments or act on them. Instrument first; build the learning
   system once there is volume to learn from.

3. **Swap the `FundRepository` backend** for a licensed or compiled feed
   (PitchBook, Preqin, Sourcescrub, Grata, Axial) or scraped-and-structured
   fund-site data, behind the same `get_all()` interface.

4. **Add embeddings / vector retrieval** once the fund universe grows to the
   hundreds and exhaustive gating becomes the bottleneck.

5. **Headless rendering** for JavaScript-heavy sites — **implemented** (see
   "JavaScript-heavy / client-side-rendered sites" above; optional Playwright
   fallback, `--render auto|force|off`). Hardening left for production: a render
   cache, a shared browser pool for batch runs, and per-domain politeness/limits.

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
