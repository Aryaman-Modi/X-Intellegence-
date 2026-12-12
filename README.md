# X Claim Intelligence

This app collects public X posts on a topic and finds the claims inside them. It groups posts by meaning, so English, Hindi and Hinglish posts making the same claim land in one group. It shows the groups on a dashboard behind a login and writes a PDF report.

```
 your computer                                          cloud (free tier)
 ┌────────────────────────────────────────────┐         ┌──────────────────────────────┐
 │ config/topics.yaml / "Add topic" form      │         │ Neon Postgres                │
 │        │                                   │ upsert  │  topics · posts · analyses   │
 │  xintel collect ── Playwright (your own X  │────────▶│  claim_groups · llm_cache    │
 │        │           login, tweet cards)     │         └──────────────┬───────────────┘
 │  xintel analyze ── local e5 + NLI per post;│  writes                │ SQL
 │        │   Gemini for names + summaries    │────────▶ ┌────────────▼───────────────┐
 │        └── LLM cache (same DB)             │          │ Render: FastAPI + Jinja     │
 └────────────────────────────────────────────┘          │ dashboard · claim pages ·   │
                                                         │ PDF (WeasyPrint + Noto Deva)│
                                                         └─────────────────────────────┘
```

## Results (12 Dec 2026)

**Live app:** https://x-claim-intel.onrender.com (login required; credentials are shared separately). The free instance sleeps when idle, so the first load can take about a minute.

| Topic | Posts | Languages (en / hi / hinglish) | Posts in a claim | Claim groups | Supporting / denying |
|---|---|---|---|---|---|
| E20 Petrol | 386 | 289 / 51 / 46 | 210 | 4 | 149 / 58 |
| UPI Charges | 399 | 313 / 23 / 63 | 232 | 4 | 138 / 94 |
| EVM and Voting | 362 | 236 / 61 / 65 | 119 | 3 | 73 / 45 |

Posts with no checkable claim about the topic (jokes, chatter, off-topic search hits) stay ungrouped.

**Sample report:** [`reports/sample-report.pdf`](reports/sample-report.pdf) covers all three topics, with Hindi rendered in Noto Devanagari.

**Accuracy** on the 37-post hand-labelled gold set ([`eval/results.md`](eval/results.md)):

| Metric | Score |
|---|---|
| Language | 100% |
| Stance accuracy | 86% |
| Grouping B-cubed F1 (precision / recall) | 0.82 (0.87 / 0.78) |
| No-claim posts left ungrouped | 3 of 4 |
| Evidence quotes verified in code | 91% |
| ATM example from the brief | all 5 checks pass |

Stance macro-F1 is 0.60. The gold set has one *neutral* post, so that one class swings the macro average.

## Set up your own copy (for other users)

Each person runs their own copy with their own free accounts. Your data, login and Gemini limit stay separate from everyone else's. Allow about 30 minutes, plus download time for the AI models (a few GB).

**What you need**
- A computer with Python 3.12 or newer, Git, Microsoft Edge or Chrome, and at least 8 GB of memory. Close other large apps while it analyses.
- An X account, a Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey), and free [Neon](https://neon.com), [Render](https://render.com) and GitHub accounts.

**1. Get the code and install it** (PowerShell, in the project folder)
```powershell
git clone <your copy of this repo>
cd <the folder it created>
python -m venv .venv
.\.venv\Scripts\python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python -m pip install -r requirements-collector.txt
copy .env.example .env
```

**2. Create the database.** In Neon, create a project and copy both connection strings: *pooled* and *direct*.

**3. Fill in `.env`.** Never commit this file.

| Setting | Value |
|---|---|
| `GEMINI_API_KEY` | your Gemini key |
| `DATABASE_URL` | Neon pooled connection string |
| `DATABASE_URL_UNPOOLED` | Neon direct connection string (long analysis runs need it) |
| `APP_USERNAME` | the name you want to sign in with |
| `APP_PASSWORD_HASH` | output of `.\.venv\Scripts\python -m xintel hash-password` |

**4. Create the tables and sign in to X once**
```powershell
.\.venv\Scripts\python -m xintel init
.\.venv\Scripts\python -m xintel login
```

**5. Put the web app online.** Push your copy to a private GitHub repo. On Render choose **New → Blueprint**, pick the repo, and enter `DATABASE_URL`, `APP_USERNAME` and `APP_PASSWORD_HASH` (the same values as in `.env`).

**6. Collect posts.** Keep the worker running on your computer, then click **Create topic and collect** in the web app:
```powershell
.\.venv\Scripts\python -m xintel worker
```

The web app, search and PDF reports work online at any time. Your computer only has to be on, with the worker running, while **new** posts are being collected and analysed. This is because the X login and the local AI models are on your computer, not on Render.

**If something goes wrong**
- *Collector machine: offline* on a topic page: the worker is not running. Start it again.
- *The paging file is too small*: the computer ran out of memory. Close other apps and click **Collect & analyse now** again.
- *Not logged in to X*: run `xintel login` again.
- The first page load can take about a minute, because Render's free plan sleeps when idle.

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
**From the web app:** keep `python -m xintel worker` running on the collector machine (the one with the X login). **Create topic and collect** on the home page, or **Collect & analyse now** on a topic page, queues a job in the database; the worker picks it up within about 5 seconds, runs collect + analyse, and the topic page shows its status and live log. The hosted app cannot search X itself, because the X login stays on the collector machine.

**From the command line:** add a block to `config/topics.yaml` and run `python -m xintel topics sync` (or use the form), then:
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
- **Source:** X's own web search, in a real browser window (Edge, else Chrome or Chromium) logged in with your own account (`xintel login`). You type your credentials yourself; the code only waits for the session cookie.
- **Reading posts:** the collector reads the tweet cards the page renders: the status link gives the id and handle, the text block gives the text and X's language tag, and the action-bar labels give reply, repost, like and view counts. The post time comes from the `<time>` tag, or else from the tweet id itself (X ids encode the exact posting time). If X sends a `SearchTimeline` API payload, it is parsed too. X dropped that payload and its `data-testid` markers in late 2026, so the card reader is the main path. Reposts and posts X tags as other languages (Malayalam, Tamil, …) are skipped. Quote counts are not shown on cards, so they are stored as 0.
- **Queries:** each topic has 6–7 queries in English, Hindi (Devanagari) and Hinglish, with `-filter:retweets`. Each query runs on both the **Top** and **Latest** tabs. The collector scrolls until it has `--per-query` posts or stops finding new ones, with random pauses between scrolls.
- **No duplicates:** the tweet id is the primary key and (topic, post) is unique. A re-run refreshes engagement counts and never adds rows twice.
- **Fallback:** `xintel import --topic <slug> posts.json|csv` loads posts from any other source using the same fields.

## How the analysis works (`xintel/pipeline`)
The pipeline is **hybrid** so that volume never depends on Gemini's rate limits. Every post gets the cheap work from local models on the CPU. Gemini is used only where quality matters most, and the number of Gemini calls grows with the number of *claims*, not posts.

| Work | Who does it | Calls |
|---|---|---|
| Language, embedding, sentiment, claim match, stance, evidence quote | local: `multilingual-e5-base` embeddings + an NLI cascade (`multilingual-MiniLMv2` screens every pair, `mDeBERTa-v3-base XNLI` re-checks the unsure ones) + rules | 0 Gemini calls per post |
| Naming a newly found claim cluster | Gemini `gemini-3.1-flash-lite` | 1 call per 8 new clusters |
| Re-reading the highest-impact or uncertain posts | Gemini `gemini-3.1-flash-lite` | `GEMINI_REFINE_BUDGET` posts per run (default 30, 10 per call) |
| Claim-group title, summary, risk, human-verification flag, entities | Gemini `gemini-3.8-flash` | the `GEMINI_SUMMARY_GROUPS` biggest groups (default 15), 6 per call, only when a group changed |
| Topic executive summary (dashboard + PDF) | Gemini `gemini-3.8-flash` | 1 per topic per run |

Both models are settings (`LLM_MODEL`, `LLM_SUMMARY_MODEL`). The collector currently uses `gemini-3.1-flash-lite` for both, because it replies much faster on the free tier.

If two different models are set and one model's quota runs out, the call falls back to the other model. If both fail, the pipeline keeps the local results.

1. **Local per-post work:**
   - **Language:** a script and word-list heuristic (Devanagari → Hindi; common romanised-Hindi words → Hinglish).
   - **Embedding:** the post text with multilingual e5, which puts translations near each other.
   - **Sentiment:** zero-shot classification with the small NLI model.
2. **Match to known claims:** known claims are the topic's existing groups plus the claim hints in `topics.yaml`. For the 3 nearest claims (cosine ≥ `CAND_MIN`), NLI reads (post, claim) and (post, "It is false that claim"). The small model scores every pair; pairs it scores between 0.10 and 0.90 are re-scored by the base model. On the gold set this gives the same scores as the base model alone, at about a third of the CPU time. The result:
   - entailment → member, stance **supports**
   - contradiction → member, stance **denies**
   - very similar but neither → member, stance **neutral**
   - otherwise → the post stays ungrouped

   Fact-check words (fake, misleading, झूठ, भ्रामक, galat…) push the stance to denies. Every claim is a single neutral English sentence, so translations, rewordings and fact-checks all land on it.
3. **Discover new claims:** unmatched posts are clustered locally (cosine ≥ `CLUSTER_MIN`). Clusters of 2 or more posts, and very high-engagement single posts, go to Gemini lite, 8 clusters per call. Gemini says whether a cluster carries a checkable claim and writes it as one neutral English sentence; clusters without one are marked "no claim". The new claims then go through step 2, so NLI still decides membership and stance. Lone low-engagement posts stay ungrouped. The LLM never compares pairs of posts.
4. **Evidence:** the post's sentence closest to the claim, checked in code to occur in the post. Posts Gemini re-reads get a model-chosen quote, kept only if it passes the same check.
5. **Gemini refinement** (budgeted): the highest-engagement posts, and posts where the NLI call was close, are re-read by Gemini, 10 per call with a JSON schema. Gemini's stance, sentiment, risk, entities and quote override the local ones. Invalid output gets one repair retry, then the local result is kept.
6. **Roll up each group**, mostly in code:
   - Statistics: earliest post, daily timeline by stance, cumulative spread, counts of posts, authors and languages, and total engagement.
   - Each post is labelled original, copy, reworded or translation.
   - **Near-identical posts from different accounts** (rapidfuzz ratio ≥ 90) are flagged as *possible coordination, not proof*.
   - The biggest groups get a Gemini 3.8 title, summary, risk reason, entities and a human-verification flag. Rules also force that flag on when a group is high or medium risk, has both supporters and deniers, or looks coordinated.
   - Post risk follows the group's risk: posts spreading the claim inherit it, denials are low, and neutral posts are capped at medium. Posts Gemini re-read keep Gemini's own risk.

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

The evaluator and the smoke test refuse to run unless they are on their own SQLite file, so they can never touch the hosted database.

`tests/smoke_fake_llm.py` runs the whole pipeline, the web pages and the PDF with a fake LLM, so it needs no API key.

## Code map
| Path | What |
|---|---|
| `xintel/collector/x_playwright.py` | login and search through Playwright; tweet-card reader plus GraphQL parser |
| `xintel/pipeline/local.py` | local embeddings, NLI cascade, sentiment, evidence sentence |
| `xintel/collector/store.py` | upsert, import/export, topic sync |
| `xintel/pipeline/` | `extract`, `grouping`, `rollup`, `textutil` (language, quote check), `llm` (Gemini, cache, rate limit), `run` |
| `xintel/web/` | FastAPI app, Jinja templates, Chart.js |
| `xintel/report/` | PDF report (HTML + SVG charts; WeasyPrint on the server, Chromium locally) |
| `eval/` | gold set, evaluator, results |
| `config/topics.yaml` | topics, queries, claim hints |

## Limitations
- Search results show long posts cut off ("Show more"). The collector stores the visible part and strips the button label, so very long posts are analysed on their first few hundred characters.
- X search returns a sample, not every post. Volumes reflect search ranking and how far the collector scrolled, and old posts are under-represented.
- Collection uses a personal X session through the web UI. X can rate-limit the account or change its GraphQL format; the parser walks the payload generically to reduce breakage. This may conflict with X's terms; use a low volume.
- Local models need about 2 GB of disk and run on the CPU. On the laptop used here, about 400 posts take 15–25 minutes to analyse. The NLI models are weaker on Hinglish than on English or Hindi, which is why unsure pairs go to the larger model and Gemini re-reads the highest-impact posts.
- Gemini calls are budgeted and cached; with the free tier a run makes roughly 5–15 calls per topic.
- Stance, risk and grouping are model judgements. Grouping thresholds were tuned on the small gold set; borderline claims can be split or merged.
- The coordination signal is text similarity only. Shared news headlines also look identical.
- The Render free tier sleeps when idle, so the first request after a pause takes about 30–60 seconds.
