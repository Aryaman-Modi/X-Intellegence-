"""Upsert posts and topic links. Re-runs never duplicate: the tweet id is the primary key and
(topic, post) is unique. Engagement counts are refreshed on each re-collect."""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import yaml
from sqlalchemy import select

from .. import config
from ..db import Post, Topic, TopicPost, session_scope, utcnow

_UPDATABLE = ("likes", "reposts", "replies", "quotes", "views", "author_followers")


def sync_topics(path: Path = config.TOPICS_FILE) -> list[str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    with session_scope() as s:
        for slug, t in data.items():
            topic = s.scalar(select(Topic).where(Topic.slug == slug))
            if not topic:
                topic = Topic(slug=slug, name=t.get("name", slug))
                s.add(topic)
            topic.name = t.get("name", slug)
            topic.description = t.get("description", "")
            topic.queries = t.get("queries", [])
            topic.claim_hints = t.get("claim_hints", [])
    return list(data)


def upsert_posts(topic_slug: str, posts: list[dict], query: str = "") -> tuple[int, int]:
    """Returns (new_posts, updated_posts)."""
    new = upd = 0
    with session_scope() as s:
        topic = s.scalar(select(Topic).where(Topic.slug == topic_slug))
        if not topic:
            raise SystemExit(f"Unknown topic '{topic_slug}'. Run: python -m xintel topics sync")
        for p in posts:
            if not p.get("id") or not (p.get("text") or "").strip():
                continue
            existing = s.get(Post, str(p["id"]))
            if existing:
                for k in _UPDATABLE:
                    if p.get(k) is not None:
                        setattr(existing, k, p[k])
                existing.collected_at = utcnow()
                upd += 1
            else:
                s.add(Post(**{k: v for k, v in p.items() if k in Post.__table__.columns}))
                new += 1
            s.flush()
            link = s.scalar(select(TopicPost).where(TopicPost.topic_id == topic.id, TopicPost.post_id == str(p["id"])))
            if not link:
                s.add(TopicPost(topic_id=topic.id, post_id=str(p["id"]), query=query[:300]))
    return new, upd


def _coerce(row: dict) -> dict:
    out = dict(row)
    out["id"] = str(out["id"])
    ca = out.get("created_at")
    if isinstance(ca, str):
        ca = ca.replace("Z", "+00:00")
        out["created_at"] = datetime.fromisoformat(ca).replace(tzinfo=None)
    for k in ("likes", "reposts", "replies", "quotes", "views", "author_followers"):
        out[k] = int(out.get(k) or 0)
    out.setdefault("url", f"https://x.com/{out.get('author_handle', 'i')}/status/{out['id']}")
    out.setdefault("author_name", "")
    out.setdefault("source", "import")
    return out


def import_file(topic_slug: str, path: Path) -> tuple[int, int]:
    """Import posts from JSON (list of objects) or CSV with columns matching the Post fields."""
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
    else:
        rows = json.loads(path.read_text(encoding="utf-8"))
    return upsert_posts(topic_slug, [_coerce(r) for r in rows], query=f"import:{path.name}")


def export_topic(topic_slug: str, path: Path) -> int:
    with session_scope() as s:
        topic = s.scalar(select(Topic).where(Topic.slug == topic_slug))
        rows = s.execute(
            select(Post).join(TopicPost, TopicPost.post_id == Post.id).where(TopicPost.topic_id == topic.id)
        ).scalars().all()
        out = []
        for p in rows:
            d = {c: getattr(p, c) for c in Post.__table__.columns.keys()}
            d["created_at"] = p.created_at.isoformat()
            d["collected_at"] = p.collected_at.isoformat()
            out.append(d)
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return len(out)
