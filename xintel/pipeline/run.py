"""Orchestrates analysis of one topic. Incremental: only posts without an analysis are sent to the LLM."""
from __future__ import annotations

from sqlalchemy import select

from .. import config
from ..db import Analysis, Post, Topic, TopicPost, session_scope
from . import llm
from .extract import extract_batch
from .grouping import assign_groups
from .rollup import rollup_topic, topic_summary
from .textutil import heuristic_language, verify_quote


def analyze_topic(slug: str, limit: int | None = None, regroup: bool = False) -> None:
    with session_scope() as s:
        topic = s.scalar(select(Topic).where(Topic.slug == slug))
        if not topic:
            raise SystemExit(f"Unknown topic {slug}")
        if regroup:
            from ..db import ClaimGroup
            for a in s.execute(select(Analysis).where(Analysis.topic_id == topic.id)).scalars():
                a.group_id = None
            s.flush()
            for g in s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == topic.id)).scalars():
                s.delete(g)
            s.flush()
        done = select(Analysis.post_id).where(Analysis.topic_id == topic.id)
        q = (select(Post).join(TopicPost, TopicPost.post_id == Post.id)
             .where(TopicPost.topic_id == topic.id, Post.id.not_in(done)).order_by(Post.created_at))
        posts = s.execute(q).scalars().all()
        if limit:
            posts = posts[:limit]
        topic_id, name, desc, hints = topic.id, topic.name, topic.description, list(topic.claim_hints or [])
    print(f"[{slug}] {len(posts)} new posts to analyse")

    # --- steps 1-3: language, extraction, validation (batched)
    B = config.EXTRACT_BATCH
    for start in range(0, len(posts), B):
        batch = posts[start:start + B]
        short = {f"p{i}": p for i, p in enumerate(batch)}
        res = extract_batch(name, desc, hints, [(k, p.text) for k, p in short.items()])
        with session_scope() as s:
            for k, p in short.items():
                ex = res.get(k)
                h_lang = heuristic_language(p.text)
                a = Analysis(topic_id=topic_id, post_id=p.id, language_heuristic=h_lang,
                             model=config.LLM_MODEL, prompt_version=config.PROMPT_VERSION)
                if ex is None:  # LLM output invalid even after repair: keep the post, mark it
                    a.language, a.llm_ok, a.stance = h_lang, False, "unclear"
                else:
                    # script-based detection is reliable for Devanagari; trust the LLM otherwise
                    a.language = "hi" if h_lang == "hi" else (ex.language if ex.language != "other" else h_lang)
                    a.relevant, a.has_claim = ex.relevant, ex.has_claim and bool(ex.claim.strip())
                    a.claim_text = ex.claim.strip() if a.has_claim else ""
                    a.stance = ex.stance if a.has_claim else "unclear"
                    a.sentiment, a.risk_level, a.risk_reason = ex.sentiment, ex.risk_level, ex.risk_reason
                    a.entities = [e.model_dump() for e in ex.entities]
                    ok, quote = verify_quote(ex.evidence_quote, p.text)
                    a.evidence_verified, a.evidence_quote = ok, quote if ok else ""
                s.add(a)
        print(f"  extracted {min(start + B, len(posts))}/{len(posts)}")

    # --- step 4: embed claim sentences
    with session_scope() as s:
        need = s.execute(select(Analysis).where(Analysis.topic_id == topic_id, Analysis.has_claim.is_(True))
                         ).scalars().all()
        need = [a for a in need if not a.embedding]
        if need:
            vecs = llm.embed([a.claim_text for a in need])
            for a, v in zip(need, vecs):
                a.embedding = v
            print(f"  embedded {len(need)} claims")

    # --- step 5-6: group, roll up, summarise
    with session_scope() as s:
        n = assign_groups(s, topic_id)
        print(f"  grouped {n} claim posts")
        topic = s.get(Topic, topic_id)
        rollup_topic(s, topic)
        if n or not topic.summary:
            topic.summary = topic_summary(s, topic) or topic.summary
    print(f"[{slug}] done")
