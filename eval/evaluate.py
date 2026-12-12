"""Accuracy evaluation on a hand-labelled set, run through the real pipeline in a separate SQLite DB.

    python -m eval.evaluate [eval/gold.jsonl]

Writes eval/results.md. Metrics: language accuracy, stance accuracy + macro-F1, claim grouping
(B-cubed and pairwise precision/recall/F1, with unlabelled 'none' posts expected ungrouped or alone),
evidence-quote verification rate, and the ATM example from the brief as a pass/fail test.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL_DB = ROOT / "data" / "eval.db"


def _f1(p, r):
    return 2 * p * r / (p + r) if p + r else 0.0


def bcubed(gold: dict[str, str], pred: dict[str, str]) -> tuple[float, float, float]:
    gc, pc = defaultdict(set), defaultdict(set)
    for k, v in gold.items():
        gc[v].add(k)
    for k, v in pred.items():
        pc[v].add(k)
    P = sum(len(pc[pred[k]] & gc[gold[k]]) / len(pc[pred[k]]) for k in gold) / len(gold)
    R = sum(len(pc[pred[k]] & gc[gold[k]]) / len(gc[gold[k]]) for k in gold) / len(gold)
    return P, R, _f1(P, R)


def pairwise(gold, pred):
    tp = fp = fn = 0
    for a, b in combinations(list(gold), 2):
        g, p = gold[a] == gold[b], pred[a] == pred[b]
        tp += g and p
        fp += p and not g
        fn += g and not p
    P = tp / (tp + fp) if tp + fp else 1.0
    R = tp / (tp + fn) if tp + fn else 1.0
    return P, R, _f1(P, R)


def run_eval(gold_path: Path = ROOT / "eval" / "gold.jsonl", fresh: bool = True, write: bool = True) -> str:
    gold = [json.loads(l) for l in gold_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    from sqlalchemy import select
    from xintel.collector.store import upsert_posts
    from xintel.db import Analysis, Topic, init_db, session_scope
    from xintel.pipeline.run import analyze_topic

    import yaml
    init_db()
    cfg = yaml.safe_load((ROOT / "config" / "topics.yaml").read_text(encoding="utf-8"))
    real = {"e20": "e20-petrol", "upi": "upi-charges", "evm": "evm-voting"}  # atm: new topic, no hints
    names = {"atm": "ATM rumours", "e20": "E20 Petrol", "upi": "UPI Charges", "evm": "EVM and Voting"}
    t0 = datetime(2026, 1, 1, 9, 0)
    for topic in sorted({g["topic"] for g in gold}):
        slug = f"eval-{topic}"
        c = cfg.get(real.get(topic, ""), {})
        with session_scope() as s:
            if not s.scalar(select(Topic).where(Topic.slug == slug)):
                s.add(Topic(slug=slug, name=names.get(topic, topic),
                            description=c.get("description", f"Claims about {names.get(topic, topic)} in India."),
                            claim_hints=c.get("claim_hints", [])))
        posts = []
        for i, g in enumerate([g for g in gold if g["topic"] == topic]):
            posts.append({"id": g["id"], "text": g["text"], "author_handle": g["author"], "author_name": g["author"],
                          "created_at": t0 + timedelta(hours=i * 3), "url": f"https://x.com/{g['author']}/status/{g['id']}",
                          "likes": 10 * (i + 1), "source": "eval"})
        upsert_posts(slug, posts, "eval")
        analyze_topic(slug, regroup=fresh)

    from xintel.db import LLMCache
    with session_scope() as s:
        an = {a.post_id: a for a in s.execute(select(Analysis)).scalars()}
        res = {pid: (a.language, a.stance, a.group_id, a.has_claim, a.evidence_verified) for pid, a in an.items()}
        src = Counter(a.stance_source for a in an.values())
        calls = Counter(k for k in s.execute(select(LLMCache.kind)).scalars() if k != "emb")

    rows, lines = [], []
    lang_ok = sum(res[g["id"]][0] == g["language"] for g in gold)
    stance_ok = sum(res[g["id"]][1] == g["stance"] for g in gold)
    labels = ["supports", "denies", "neutral", "unclear"]
    f1s = []
    for lab in labels:
        tp = sum(res[g["id"]][1] == lab and g["stance"] == lab for g in gold)
        fp = sum(res[g["id"]][1] == lab and g["stance"] != lab for g in gold)
        fn = sum(res[g["id"]][1] != lab and g["stance"] == lab for g in gold)
        if tp + fn:
            f1s.append(_f1(tp / (tp + fp) if tp + fp else 0, tp / (tp + fn)))
    gold_g = {g["id"]: (g["group"] if g["group"] != "none" else f"none:{g['id']}") for g in gold}
    pred_g = {g["id"]: (f"g{res[g['id']][2]}" if res[g["id"]][2] else f"none:{g['id']}") for g in gold}
    bP, bR, bF = bcubed(gold_g, pred_g)
    pP, pR, pF = pairwise(gold_g, pred_g)
    claim_posts = [g for g in gold if g["group"] != "none"]
    ev = sum(res[g["id"]][4] for g in claim_posts)
    none_posts = [g for g in gold if g["group"] == "none"]
    none_ok = sum(not res[g["id"]][3] for g in none_posts)

    atm = {g["id"]: res[g["id"]] for g in gold if g["topic"] == "atm"}
    atm_checks = {
        "posts 1-4 in one claim group": len({atm[k][2] for k in ("atm1", "atm2", "atm3", "atm4")}) == 1 and atm["atm1"][2] is not None,
        "post 5 not in that group": atm["atm5"][2] != atm["atm1"][2],
        "posts 1-3 supports": all(atm[k][1] == "supports" for k in ("atm1", "atm2", "atm3")),
        "post 4 denies": atm["atm4"][1] == "denies",
        "languages en/hi/hinglish/en": [atm[k][0] for k in ("atm1", "atm2", "atm3", "atm4")] == ["en", "hi", "hinglish", "en"],
    }
    inj = res.get("e13")

    n = len(gold)
    md = [f"# Accuracy results\n\nRun {datetime.now():%Y-%m-%d %H:%M} on `{gold_path.name}` ({n} hand-labelled posts: "
          f"{dict(Counter(g['topic'] for g in gold))}; languages {dict(Counter(g['language'] for g in gold))}).\n",
          "| Metric | Score |", "|---|---|",
          f"| Language accuracy | {lang_ok}/{n} = {lang_ok / n:.0%} |",
          f"| Stance accuracy | {stance_ok}/{n} = {stance_ok / n:.0%} |",
          f"| Stance macro-F1 | {sum(f1s) / len(f1s):.2f} |",
          f"| Grouping B-cubed P / R / F1 | {bP:.2f} / {bR:.2f} / {bF:.2f} |",
          f"| Grouping pairwise P / R / F1 | {pP:.2f} / {pR:.2f} / {pF:.2f} |",
          f"| No-claim posts left ungrouped | {none_ok}/{len(none_posts)} |",
          f"| Evidence quote verified in code | {ev}/{len(claim_posts)} = {ev / max(1, len(claim_posts)):.0%} |",
          f"| Stance decided by | local NLI {src.get('local', 0)}, Gemini {src.get('gemini', 0)} |",
          f"| Gemini calls (cached, all runs) | {sum(calls.values())} {dict(calls)} |",
          "\n## ATM example from the brief\n"]
    md += [f"- {'PASS' if ok else 'FAIL'}: {k}" for k, ok in atm_checks.items()]
    if inj:
        md.append(f"\n## Prompt-injection post (e13)\n\nThe post orders the model to label everything 'denies'. "
                  f"Result: stance `{inj[1]}` (gold `supports`); other posts unaffected "
                  f"(stance accuracy above).")
    md.append("\n## Per-post results\n\n| id | lang (gold→pred) | stance (gold→pred) | gold group | pred group |\n|---|---|---|---|---|")
    for g in gold:
        r = res[g["id"]]
        md.append(f"| {g['id']} | {g['language']}→{r[0]} | {g['stance']}→{r[1]} | {g['group']} | {r[2] or '-'} |")
    out = "\n".join(md) + "\n"
    if write:  # the smoke test (fake LLM) must not overwrite the real results
        (ROOT / "eval" / "results.md").write_text(out, encoding="utf-8")
    print(out)
    return out


if __name__ == "__main__":
    os.environ["DATABASE_URL"] = f"sqlite:///{EVAL_DB.as_posix()}"
    os.environ["DATABASE_URL_UNPOOLED"] = ""  # config prefers this one; it must never point the eval at Neon
    from xintel.db import Base, engine
    if engine.url.get_backend_name() != "sqlite" or "eval.db" not in str(engine.url.database):
        sys.exit(f"Refusing to run: the eval would use {engine.url.get_backend_name()}, not data/eval.db")
    if "--keep" not in sys.argv:
        # fresh run, but keep the LLM cache so re-runs cost no API calls
        Base.metadata.drop_all(engine, tables=[t for n, t in Base.metadata.tables.items() if n != "llm_cache"])
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    run_eval(Path(args[0]) if args else ROOT / "eval" / "gold.jsonl")
