"""Central settings, read from environment / .env. Thresholds live here so they can be tuned live."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("XINTEL_DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _db_url() -> str:
    # Local batch jobs (collect/analyze) prefer Neon's direct connection: long CPU-bound steps keep a
    # transaction open, and only a direct connection accepts the setting that allows that (see db.py).
    # The web app on Render has only DATABASE_URL (pooled).
    url = os.getenv("DATABASE_URL", "").strip()
    if not url.startswith("sqlite"):  # a script that points DATABASE_URL at SQLite must stay on SQLite
        url = (os.getenv("DATABASE_URL_UNPOOLED") or url).strip()
    if not url:
        return f"sqlite:///{(DATA_DIR / 'xintel.db').as_posix()}"
    # Neon gives postgres:// or postgresql:// URLs; use the psycopg3 driver.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _db_url()

# --- LLM (Gemini) ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# Critical outputs (group summaries, risk, topic executive summary in dashboard + PDF):
LLM_SUMMARY_MODEL = os.getenv("LLM_SUMMARY_MODEL", "gemini-3.8-flash")
# Lighter LLM jobs (naming newly discovered claim clusters, refining top high-impact posts):
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.1-flash-lite")
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")  # only used if LOCAL models are off
LLM_RPM = int(os.getenv("LLM_RPM", "8"))  # free tier is ~10 requests/min; stay under it
EXTRACT_BATCH = int(os.getenv("EXTRACT_BATCH", "10"))
GEMINI_REFINE_BUDGET = int(os.getenv("GEMINI_REFINE_BUDGET", "30"))  # posts per run re-read by Gemini
GEMINI_SUMMARY_GROUPS = int(os.getenv("GEMINI_SUMMARY_GROUPS", "15"))  # biggest groups summarised per topic
PROMPT_VERSION = "v5"

# --- Claim matching thresholds (local models) ---
CAND_MIN = float(os.getenv("CAND_MIN", "0.80"))          # e5 cosine to consider a claim group a candidate
SIM_JOIN = float(os.getenv("SIM_JOIN", "0.88"))          # cosine high enough to join when NLI is weak but > 0.15
NLI_MIN = float(os.getenv("NLI_MIN", "0.50"))            # support/deny score needed to accept membership
CLUSTER_MIN = float(os.getenv("CLUSTER_MIN", "0.86"))    # cosine between unmatched posts to form a new cluster
GROUP_TOP_K = 3
NEAR_DUP_RATIO = float(os.getenv("NEAR_DUP_RATIO", "90"))  # rapidfuzz ratio for "near-identical"

# --- Web ---
APP_USERNAME = os.getenv("APP_USERNAME", "admin")
APP_PASSWORD_HASH = os.getenv("APP_PASSWORD_HASH", "")
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")

# --- Collector ---
X_PROFILE_DIR = DATA_DIR / "x_profile"
TOPICS_FILE = ROOT / "config" / "topics.yaml"
