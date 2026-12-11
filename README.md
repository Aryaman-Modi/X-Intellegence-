# X Claim Intelligence

This app collects public X posts on a topic and finds the claims inside them. It groups posts by meaning, so English, Hindi and Hinglish posts making the same claim land in one group. It shows the groups on a dashboard behind a login and writes a PDF report.

```
 your computer                                          cloud (free tier)
 ┌────────────────────────────────────────────┐         ┌──────────────────────────────┐
 │ config/topics.yaml / "Add topic" form      │         │ Neon Postgres                │
 │        │                                   │ upsert  │  topics · posts · analyses   │
 │  xintel collect ── Playwright (your own X  │────────▶│  claim_groups · llm_cache    │
 │        │           login, SearchTimeline)  │         └──────────────┬───────────────┘
 │  xintel analyze ── Gemini (extract, judge, │  writes                │ SQL
 │        │           summarise) + embeddings │────────▶ ┌────────────▼───────────────┐
 │        └── LLM cache (same DB)             │          │ Render: FastAPI + Jinja     │
 └────────────────────────────────────────────┘          │ dashboard · claim pages ·   │
                                                         │ PDF (WeasyPrint + Noto Deva)│
                                                         └─────────────────────────────┘
```

## Setup (collector machine, Windows/macOS/Linux)

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-collector.txt
.\.venv\Scripts\python -m playwright install chromium
copy .env.example .env      # then fill in GEMINI_API_KEY (and DATABASE_URL for Neon)
.\.venv\Scripts\python -m xintel init            # create tables, load config/topics.yaml
.\.venv\Scripts\python -m xintel login           # a browser opens: log in to X yourself, once
.\.venv\Scripts\python -m xintel run --topic e20-petrol      # collect + analyse
.\.venv\Scripts\python -m xintel status
.\.venv\Scripts\python -m xintel report --out reports\report.pdf
```

To run the web app locally, use `uvicorn xintel.web.app:app --reload`. The login comes from `APP_USERNAME` and `APP_PASSWORD_HASH`; make the hash with `python -m xintel hash-password`.

### New topic (as in the review call)
Add a block to `config/topics.yaml` and run `python -m xintel topics sync`, or use the **Add a topic** form on the home page. Then:
```powershell
.\.venv\Scripts\python -m xintel run --topic <slug>
```
Use `--query "..."` (repeatable) to try search terms without editing the config. `--per-query 60` collects more posts per query.

## Deploy (Render + Neon, free)
1. Create a Neon project and copy its connection string into `DATABASE_URL` in your local `.env`. The collector then writes straight to the hosted DB.
2. Push this repo to a private GitHub repo. On Render, choose **New → Blueprint** and point it at the repo; it reads `render.yaml`. Set `DATABASE_URL`, `APP_USERNAME` and `APP_PASSWORD_HASH`.
3. Every git push redeploys, so a small live change is one commit.
4. **After 14 days:** run `python -m xintel teardown --yes` (this drops all data), then delete the Render service and the Neon project.

## Collection method
- **Source:** X's own web search, in a real Chromium window logged in with your own account (`xintel login`). You type your credentials yourself; the code only waits for the session cookie. The collector does not scrape HTML. It listens to the `SearchTimeline` GraphQL responses the page itself receives, so ids, timestamps, authors and like/repost/reply/quote/view counts are exact.
- **Queries:** each topic has 6–7 queries in English, Hindi (Devanagari) and Hinglish, with `-filter:retweets`. Each query runs on both the **Top** and **Latest** tabs. The collector scrolls until it has `--per-query` posts or stops finding new ones, with random pauses between scrolls.
- **No duplicates:** the tweet id is the primary key and (topic, post) is unique. A re-run refreshes engagement counts and never adds rows twice.
- **Fallback:** `xintel import --topic <slug> posts.json|csv` loads posts from any other source using the same fields.

## How the analysis works (`xintel/pipeline`)
1. **Language:** a script and word-list heuristic tags each post: Devanagari → Hindi, common romanised-Hindi words → Hinglish. The LLM also labels the language. Devanagari detection overrides the LLM; for Latin script the LLM's label wins.
2. **Extract** (Gemini, 10 posts per call, JSON mode): for each post the model returns
   - its claim, rewritten as **one neutral English sentence stated affirmatively**, even when the post denies it
   - stance, sentiment, risk level with a reason, entities, and an evidence quote

   Rewriting every claim the same way is what puts translations, rewordings and fact-checks of one claim into the same group.
3. **Validate in code:**
   - Each item is checked against a Pydantic schema. Invalid JSON gets one repair retry, and posts the model skipped are retried once.
   - A post whose output is still invalid is kept, marked `llm_ok=false`, and set to stance `unclear`.
   - The evidence quote must occur verbatim in the post (after Unicode and whitespace normalisation); otherwise it is dropped.
4. **Find candidate groups:** the claim sentences are embedded with `gemini-embedding-001`. Each post is compared with the existing group centroids of its topic, oldest post first:
   - below 0.78 similarity → it starts a new group
   - above 0.93 → it joins the closest group
   - in between → it goes to step 5 with its 3 closest groups
5. **Adjudicate** (LLM, up to 15 posts per call): the model decides whether a post's claim is the same as one of its candidates. Posts with no claim stay ungrouped. The LLM never compares every pair of posts.
6. **Roll up each group**, mostly in code:
   - Statistics: earliest post, daily timeline by stance, cumulative spread, counts of posts, authors and languages, and total engagement.
   - Each post is labelled original, copy, reworded or translation.
   - **Near-identical posts from different accounts** (rapidfuzz ratio ≥ 90) are flagged as *possible coordination, not proof*.
   - Groups with 2 or more posts get an LLM title, summary, risk reason and a human-verification flag. Rules also force that flag on when a group is high or medium risk, has both supporters and deniers, or looks coordinated.

**Safety and cost:**
- Posts are HTML-escaped and wrapped in `<post>` tags. The system prompt tells the model to treat them as data and ignore any instructions inside them; the eval set includes a prompt-injection post.
- Output is JSON only, and the model has no tools.
- Every LLM and embedding call is cached in `llm_cache`, keyed by a hash of model, prompt version and input.
- Requests are rate-limited (`LLM_RPM`) and retried on 429 or 5xx errors.
- The app never decides whether a claim is true. It shows the denying posts and fact-checks, and flags groups for a human to verify.

## Accuracy
```powershell
.\.venv\Scripts\python -m eval.evaluate      # writes eval/results.md
```
`eval/gold.jsonl` holds hand-labelled posts covering the ATM example from the brief plus all three topics in English, Hindi and Hinglish, including a near-copy and a prompt-injection post. The evaluator runs the real pipeline in a separate SQLite DB. It reports:
- language accuracy
- stance accuracy and macro-F1
- grouping B-cubed and pairwise precision, recall and F1
- the share of evidence quotes verified in code
- pass/fail checks for the ATM example

`tests/smoke_fake_llm.py` runs the whole pipeline, the web pages and the PDF with a fake LLM, so it needs no API key.

## Code map
| Path | What |
|---|---|
| `xintel/collector/x_playwright.py` | login and search through Playwright, GraphQL tweet parser |
| `xintel/collector/store.py` | upsert, import/export, topic sync |
| `xintel/pipeline/` | `extract`, `grouping`, `rollup`, `textutil` (language, quote check), `llm` (Gemini, cache, rate limit), `run` |
| `xintel/web/` | FastAPI app, Jinja templates, Chart.js |
| `xintel/report/` | PDF report (HTML + SVG charts; WeasyPrint on the server, Chromium locally) |
| `eval/` | gold set, evaluator, results |
| `config/topics.yaml` | topics, queries, claim hints |

## Limitations
- X search returns a sample, not every post. Volumes reflect search ranking and how far the collector scrolled, and old posts are under-represented.
- Collection uses a personal X session through the web UI. X can rate-limit the account or change its GraphQL format; the parser walks the payload generically to reduce breakage. This may conflict with X's terms; use a low volume.
- The free Gemini tier allows only a few requests per minute, so analysing 300 posts takes roughly 10–15 minutes on the first run. Re-runs hit the cache.
- Stance, risk and grouping are model judgements. Grouping thresholds were tuned on the small gold set; borderline claims can be split or merged.
- The coordination signal is text similarity only. Shared news headlines also look identical.
- The Render free tier sleeps when idle, so the first request after a pause takes about 30–60 seconds.
