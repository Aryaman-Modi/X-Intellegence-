"""Database schema (SQLAlchemy 2). Works on SQLite locally and Postgres (Neon) in the cloud."""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
    create_engine, event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Topic(Base):
    __tablename__ = "topics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    queries: Mapped[list] = mapped_column(JSON, default=list)       # X search queries (EN/HI/Hinglish)
    claim_hints: Mapped[list] = mapped_column(JSON, default=list)   # claims the brief asks us to look for
    summary: Mapped[str] = mapped_column(Text, default="")          # LLM executive summary (from stats)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Post(Base):
    """One X post. tweet id is the primary key, so re-runs upsert instead of duplicating."""
    __tablename__ = "posts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    author_handle: Mapped[str] = mapped_column(String(100), index=True)
    author_name: Mapped[str] = mapped_column(String(200), default="")
    author_id: Mapped[str] = mapped_column(String(32), default="")
    author_followers: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    url: Mapped[str] = mapped_column(String(300))
    lang_x: Mapped[str] = mapped_column(String(16), default="")      # language tag X reports
    likes: Mapped[int] = mapped_column(Integer, default=0)
    reposts: Mapped[int] = mapped_column(Integer, default=0)
    replies: Mapped[int] = mapped_column(Integer, default=0)
    quotes: Mapped[int] = mapped_column(Integer, default=0)
    views: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(32), default="playwright")
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    @property
    def engagement(self) -> int:
        return (self.likes or 0) + (self.reposts or 0) + (self.replies or 0) + (self.quotes or 0)


class TopicPost(Base):
    __tablename__ = "topic_posts"
    __table_args__ = (UniqueConstraint("topic_id", "post_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[str] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    query: Mapped[str] = mapped_column(String(300), default="")


class ClaimGroup(Base):
    __tablename__ = "claim_groups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), index=True)
    canonical_claim: Mapped[str] = mapped_column(Text)              # neutral English sentence
    centroid: Mapped[list] = mapped_column(JSON, default=list)       # mean of member post embeddings
    claim_vec: Mapped[list] = mapped_column(JSON, default=list)      # embedding of canonical_claim
    origin: Mapped[str] = mapped_column(String(16), default="")      # hint | discovered
    entities: Mapped[list] = mapped_column(JSON, default=list)
    title: Mapped[str] = mapped_column(String(200), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    risk_level: Mapped[str] = mapped_column(String(16), default="none")
    risk_reason: Mapped[str] = mapped_column(Text, default="")
    needs_human_verification: Mapped[bool] = mapped_column(Boolean, default=False)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)          # counts, timeline, coordination...
    summarized_n: Mapped[int] = mapped_column(Integer, default=0)    # post count at last LLM summary
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    analyses: Mapped[list["Analysis"]] = relationship(back_populates="group")


class Analysis(Base):
    """LLM + code analysis of one post within one topic."""
    __tablename__ = "analyses"
    __table_args__ = (UniqueConstraint("topic_id", "post_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[str] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    language: Mapped[str] = mapped_column(String(16), default="en")   # en | hi | hinglish | other
    language_heuristic: Mapped[str] = mapped_column(String(16), default="en")
    relevant: Mapped[bool] = mapped_column(Boolean, default=True)
    has_claim: Mapped[bool] = mapped_column(Boolean, default=False)
    claim_text: Mapped[str] = mapped_column(Text, default="")         # neutral English proposition
    stance: Mapped[str] = mapped_column(String(16), default="unclear")  # supports|denies|neutral|unclear
    relation: Mapped[str] = mapped_column(String(16), default="")     # original|copy|reworded|translation
    sentiment: Mapped[str] = mapped_column(String(16), default="neutral")
    risk_level: Mapped[str] = mapped_column(String(16), default="none")
    risk_reason: Mapped[str] = mapped_column(Text, default="")
    entities: Mapped[list] = mapped_column(JSON, default=list)
    evidence_quote: Mapped[str] = mapped_column(Text, default="")
    evidence_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    embedding: Mapped[list] = mapped_column(JSON, default=list)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("claim_groups.id", ondelete="SET NULL"), index=True, nullable=True)
    group_similarity: Mapped[float] = mapped_column(Float, default=0.0)
    group_method: Mapped[str] = mapped_column(String(16), default="")  # nli|similarity|seed|noclaim|"" (pending)
    p_entail: Mapped[float] = mapped_column(Float, default=0.0)
    p_contra: Mapped[float] = mapped_column(Float, default=0.0)
    stance_source: Mapped[str] = mapped_column(String(16), default="local")  # local | gemini
    llm_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    model: Mapped[str] = mapped_column(String(64), default="")
    prompt_version: Mapped[str] = mapped_column(String(16), default="")
    analyzed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    group: Mapped[ClaimGroup | None] = relationship(back_populates="analyses")
    post: Mapped[Post] = relationship()


class LLMCache(Base):
    __tablename__ = "llm_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    response: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Job(Base):
    """A collect + analyse request made from the web app; run by `xintel worker` on the collector machine."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|running|done|failed
    per_query: Mapped[int] = mapped_column(Integer, default=20)
    stage: Mapped[str] = mapped_column(String(200), default="")
    log: Mapped[str] = mapped_column(Text, default="")
    requested_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class WorkerBeat(Base):
    """Last time the collector worker checked in, so the web app can say whether it is online."""
    __tablename__ = "worker_beat"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    host: Mapped[str] = mapped_column(String(100), default="")
    seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


if config.DATABASE_URL.startswith("sqlite"):
    _connect_args = {"check_same_thread": False, "timeout": 2}
elif os.getenv("DATABASE_URL_UNPOOLED"):
    # direct connection: allow transactions to stay open during long local NLI / Gemini steps
    _connect_args = {"options": "-c idle_in_transaction_session_timeout=0"}
else:
    _connect_args = {}
engine = create_engine(config.DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True, future=True)

if config.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):  # noqa: ANN001
        dbapi_conn.execute("PRAGMA foreign_keys=ON")
        dbapi_conn.execute("PRAGMA journal_mode=WAL")  # readers don't block on the writer

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


def init_db() -> None:
    Base.metadata.create_all(engine)


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
