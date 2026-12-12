# Demo script (5 minutes) and review-call prep

Before recording, open https://x-claim-intel.onrender.com once and wait for it to wake (about 1 minute on the free plan). Log in as `admin`; the password is in `data/web_login.txt`.

## Video, about 5 minutes

1. **Problem and design (0:00–0:45).** Show the README diagram.
   - Posts are collected from X search in a real logged-in browser and stored in Neon.
   - Local multilingual models do the per-post work: language, meaning vectors, claim matching, stance and evidence. This has no rate limit, so it scales to many posts.
   - Gemini only names new claims, re-reads the 30 highest-impact posts per topic, and writes the summaries.
   - The app never decides whether a claim is true.
2. **Home page (0:45–1:15).**
   - The 3 topics: 386 / 399 / 362 posts, with the English / Hindi / Hinglish split.
   - Type a Hindi or Hinglish word in the top search box, e.g. `इंजन` or `kharab`, to show cross-language search.
3. **Topic page: E20 Petrol (1:15–2:30).**
   - The executive summary is written by Gemini.
   - Point at the KPIs and charts: posts per day, languages, risk.
   - **Top claims**: the supporting vs denying bars.
   - **High-risk posts.**
   - The post table: filter by `Hindi` + `supports`, then search `mileage`.
4. **Claim page: "E20 petrol causes vehicle engine damage" (2:30–3:45).**
   - **Spread over time**: daily bars by stance, plus a cumulative line.
   - **Earliest collected post.**
   - Supporting vs denying posts. Each shows its language, a highlighted evidence quote with "found verbatim in the post", and how it was grouped (NLI or similarity).
   - The **needs human verification** banner and the risk reason.
   - Point out that English, Hindi and Hinglish posts sit in the same claim.
5. **PDF (3:45–4:15).** Click *Download PDF report* and scroll to a Hindi post to show it renders correctly.
6. **Accuracy and limits (4:15–5:00).** Show `eval/results.md`:
   - All 5 ATM-example checks pass.
   - Stance 86%, grouping F1 0.82, language 100%.
   - Name the limits: X search is a sample; long posts are truncated; "coordination" means similar text, not proof.

## Review call: collect a new topic live

**Before the call**, start the collector worker on the laptop, in the project folder, and leave the window open:

```powershell
.\.venv\Scripts\python.exe -m xintel worker
```

The hosted app has no X login, so it cannot search X itself. A click in the web app queues a job in Neon; this worker (on the laptop, with the saved X login) picks it up within about 5 seconds, runs collect + analyse, and streams its log back to the topic page.

1. In the web app, fill **Add a topic** (name, description, 3–4 search queries such as `"petrol price" hike -filter:retweets`, optional claims to look for, posts per query 15–20) and click **Create topic and collect**.
2. The topic page shows "Collector machine: online", then the job status and live log. Edge opens on the laptop with the saved X login. Collection takes about 1 minute per query, analysis of about 150 posts about 5–8 minutes. The page reloads itself when the job finishes.
3. **Collect & analyse now** on any topic page re-runs collection for that topic (re-runs never duplicate posts).
4. If the page says the collector is offline, the worker window was closed: start it again. A job left half-done by a closed worker is marked failed when the worker restarts; click the button again.

Manual fallback, same result: `xintel collect --topic <slug> --per-query 20`, then `xintel analyze --topic <slug>`.

## Review call: small live changes that are easy to show

Each is one edit plus `git push`; Render redeploys in about 2 minutes.
- Change the risk colours or KPI labels: `xintel/web/templates/topic.html`.
- Add a claim hint for a topic: `config/topics.yaml`, then `xintel topics sync` and `xintel analyze --topic <slug> --regroup`.
- Change how many posts Gemini re-reads: `GEMINI_REFINE_BUDGET` in `.env`.
- Tighten or loosen grouping: `NLI_MIN` / `SIM_JOIN` in `xintel/config.py`, then `--regroup`.

## After 14 days

1. Run `.\.venv\Scripts\python.exe -m xintel teardown --yes` (this deletes all data).
2. Delete the Render service.
3. Delete the Neon project, which includes the `backup-before-restore-eval-overwrite` branch.
