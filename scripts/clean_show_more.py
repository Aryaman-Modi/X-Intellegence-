"""One-off cleanup: remove the "Show more" button label that the first collection run saved at the end
of truncated posts (and from evidence quotes taken from them). Safe to re-run.
    .venv\\Scripts\\python scripts\\clean_show_more.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sqlalchemy import select  # noqa: E402

from xintel.collector.x_playwright import strip_show_more  # noqa: E402
from xintel.db import Analysis, Post, session_scope  # noqa: E402

with session_scope() as s:
    n_posts = n_quotes = 0
    for p in s.scalars(select(Post).where(Post.text.like("%Show more%"))):
        t = strip_show_more(p.text)
        if t != p.text:
            p.text, n_posts = t, n_posts + 1
    for a in s.scalars(select(Analysis).where(Analysis.evidence_quote.like("%Show more%"))):
        q = strip_show_more(a.evidence_quote)
        if q != a.evidence_quote:
            a.evidence_quote, n_quotes = q, n_quotes + 1
print(f"cleaned {n_posts} posts and {n_quotes} evidence quotes")
