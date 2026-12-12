"""Analysis of one topic. Hybrid by design:

  every post  -> local models (language, embedding, sentiment, claim match + stance via NLI, evidence)
  Gemini lite -> names newly discovered claim clusters; re-reads the top-N highest-impact posts
  Gemini 3.8  -> claim-group titles/summaries/risk and the topic executive summary (dashboard + PDF)

Incremental: only posts without an analysis get the per-post work; all Gemini calls are cached.
"""
from __future__ import annotations

import re

import numpy as np
from sqlalchemy import select

from .. import config
from ..db import Analysis, ClaimGroup, Post, Topic, TopicPost, session_scope
from . import local
from .grouping import discover, match_posts, refresh_centroids
from .rollup import RISK_ORDER, rollup_topic, topic_summary
from .textutil import heuristic_language, verify_quote

_ACRO = re.compile(r"(?<![\w#@])([A-Z][A-Z0-9]{1,6})(?![\w])")
_TAG = re.compile(r"#(\w{3,40})")
_STOP_ACRO = {"RT", "OK", "TV", "AM", "PM", "IT", "US", "UK", "THE", "AND", "NO", "YES", "PLS", "BJP4"}


def _heuristic_entities(text: str, group_entities: list[dict]) -> list[dict]:
    out, seen = [], set()
    low = text.casefold()
    for e in group_entities or []:
        n = str(e.get("name", ""))
        if n and n.casefold() in low and n.casefold() not in seen:
            out.append({"name": n, "type": e.get("type", "other")})
            seen.add(n.casefold())
    for m in _ACRO.findall(text):
        if m not in _STOP_ACRO and m.casefold() not in seen:
            out.append({"name": m, "type": "other"})
            seen.add(m.casefold())
    for m in _TAG.findall(text):
        if m.casefold() not in seen:
            out.append({"name": "#" + m, "type": "hashtag"})
            seen.add(m.casefold())
    return out[:8]


def _post_risk(group: ClaimGroup | None, stance: str) -> tuple[str, str]:
    if group is None:
        return "none", ""
    gr = group.risk_level or "low"
    if stance == "supports":
        return gr, group.risk_reason or "Spreads the claim"
    if stance == "denies":
        return ("low" if RISK_ORDER.get(gr, 0) else "none"), "Denies or fact-checks the claim"
    return (gr if RISK_ORDER.get(gr, 0) <= 1 else "medium"), "Discusses the claim without taking a side"


def analyze_topic(slug: str, limit: int | None = None, regroup: bool = False, refine: bool = True) -> None:
    with session_scope() as s:
        topic = s.scalar(select(Topic).where(Topic.slug == slug))
        if not topic:
            raise SystemExit(f"Unknown topic {slug}")
        if regroup:
            for a in s.execute(select(Analysis).where(Analysis.topic_id == topic.id)).scalars():
                a.group_id, a.group_method, a.has_claim, a.claim_text = None, "", False, ""
                a.stance, a.stance_source, a.evidence_quote, a.evidence_verified = "unclear", "local", "", False
            s.flush()
            for g in s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == topic.id)).scalars():
                s.delete(g)
        done = select(Analysis.post_id).where(Analysis.topic_id == topic.id)
        posts = s.execute(select(Post).join(TopicPost, TopicPost.post_id == Post.id)
                          .where(TopicPost.topic_id == topic.id, Post.id.not_in(done))
                          .order_by(Post.created_at)).scalars().all()
        if limit:
            posts = posts[:limit]
        topic_id = topic.id
    print(f"[{slug}] {len(posts)} new posts")

    # --- 1. local per-post work: language, embedding, sentiment
    if posts:
        texts = [p.text for p in posts]
        vecs = local.embed(texts)
        sents = local.sentiment(texts)
        with session_scope() as s:
            for p, v, se in zip(posts, vecs, sents):
                lang = heuristic_language(p.text)
                s.add(Analysis(topic_id=topic_id, post_id=p.id, language=lang, language_heuristic=lang,
                               embedding=[round(float(x), 6) for x in v], sentiment=se,
                               model=f"local:{local.EMB_MODEL.split('/')[-1]}", prompt_version=config.PROMPT_VERSION))
        print(f"  local analysis done for {len(posts)} posts")

    with session_scope() as s:
        topic = s.get(Topic, topic_id)
        rows = s.execute(select(Post).join(TopicPost, TopicPost.post_id == Post.id)
                         .where(TopicPost.topic_id == topic_id)).scalars().all()
        texts = {p.id: p.text for p in rows}
        eng = {p.id: p.engagement for p in rows}

        def pending():
            return s.execute(select(Analysis).where(Analysis.topic_id == topic_id, Analysis.group_id.is_(None),
                                                    Analysis.group_method == "")).scalars().all()

        # --- 2. match against known claims (local NLI), 3. discover new claims, match again
        n1 = match_posts(s, topic, pending(), texts)
        new_groups = discover(s, topic, texts, eng)
        n2 = match_posts(s, topic, pending(), texts) if new_groups else 0
        refresh_centroids(s, topic_id)
        print(f"  matched {n1 + n2} posts to claims; {new_groups} new claim(s) discovered")

        # --- 4. evidence quote for grouped posts (closest sentence; verified in code)
        groups = {g.id: g for g in s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == topic_id)).scalars()}
        for a in s.execute(select(Analysis).where(Analysis.topic_id == topic_id, Analysis.group_id.is_not(None),
                                                  Analysis.evidence_quote == "")).scalars():
            g = groups[a.group_id]
            q = local.best_sentence(texts[a.post_id], np.array(g.claim_vec))
            ok, quote = verify_quote(q, texts[a.post_id])
            a.evidence_verified, a.evidence_quote = ok, quote if ok else ""

    # --- 5. Gemini re-reads the highest-impact posts (budgeted)
    if refine and config.GEMINI_API_KEY and config.GEMINI_REFINE_BUDGET > 0:
        _refine(topic_id)

    # --- 6. roll up groups (Gemini 3.8 for the biggest), per-post risk and entities, topic summary
    with session_scope() as s:
        topic = s.get(Topic, topic_id)
        rollup_topic(s, topic)
        groups = {g.id: g for g in s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == topic_id)).scalars()}
        for a in s.execute(select(Analysis).where(Analysis.topic_id == topic_id)).scalars():
            g = groups.get(a.group_id)
            if a.stance_source != "gemini":
                a.risk_level, a.risk_reason = _post_risk(g, a.stance)
                a.entities = _heuristic_entities(texts[a.post_id], g.entities if g else [])
        topic.summary = topic_summary(s, topic) or topic.summary
    from . import llm
    llm.flush_cache()
    print(f"[{slug}] done (NLI pairs: {local.stats['fast']} screened by the small model, "
          f"{local.stats['precise']} re-checked by the base model)")


def _norm_claim(c: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (c or "").lower()).strip()


def _refine(topic_id: int) -> None:
    from .extract import extract_batch
    with session_scope() as s:
        topic = s.get(Topic, topic_id)
        rows = s.execute(select(Analysis, Post).join(Post, Post.id == Analysis.post_id)
                         .where(Analysis.topic_id == topic_id, Analysis.group_id.is_not(None),
                                Analysis.stance_source == "local")).all()
        # most engagement first; uncertain local stances (NLI close call) get a boost
        rows.sort(key=lambda r: -(r[1].engagement + 1) * (3 if abs(r[0].p_entail - r[0].p_contra) < 0.3 else 1))
        rows = rows[: config.GEMINI_REFINE_BUDGET]
        if not rows:
            return
        groups = {g.id: g for g in s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == topic_id)).scalars()}
        # One claim per batch: Gemini's stance is only meaningful relative to the post's own group claim,
        # so each batch carries just that claim and the stance is taken only if Gemini judged that claim.
        by_group: dict[int, list] = {}
        for r in rows:
            by_group.setdefault(r[0].group_id, []).append(r)
        batches = [(gid, rs[i:i + config.EXTRACT_BATCH]) for gid, rs in by_group.items()
                   for i in range(0, len(rs), config.EXTRACT_BATCH)]
        n = 0
        for gid, chunk in batches:
            claim = groups[gid].canonical_claim
            short = {f"p{i}": r for i, r in enumerate(chunk)}
            try:
                res = extract_batch(topic.name, topic.description, [claim], [(k, r[1].text) for k, r in short.items()])
            except Exception as e:
                print(f"    Gemini refinement skipped ({e})")
                return
            for k, (a, p) in short.items():
                ex = res.get(k)
                if ex is None:
                    continue
                same_claim = _norm_claim(ex.claim) == _norm_claim(claim)
                if ex.has_claim and same_claim and ex.stance in ("supports", "denies", "neutral"):
                    a.stance = ex.stance
                if a.language_heuristic != "hi" and ex.language in ("en", "hi", "hinglish"):
                    a.language = ex.language
                a.sentiment, a.risk_level, a.risk_reason = ex.sentiment, ex.risk_level, ex.risk_reason
                a.entities = [e.model_dump() for e in ex.entities]
                ok, quote = verify_quote(ex.evidence_quote, p.text)
                if ok:
                    a.evidence_quote, a.evidence_verified = quote, True
                a.stance_source, a.model = "gemini", config.LLM_MODEL
                n += 1
        print(f"  Gemini refined {n} high-impact posts")
