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
    url = os.getenv("DATABASE_URL", "").strip()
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
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-2.5-flash")
LLM_SUMMARY_MODEL = os.getenv("LLM_SUMMARY_MODEL", LLM_MODEL)
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")
LLM_RPM = int(os.getenv("LLM_RPM", "8"))  # free tier is ~10 requests/min; stay under it
EXTRACT_BATCH = int(os.getenv("EXTRACT_BATCH", "10"))
PROMPT_VERSION = "v3"

# --- Claim grouping thresholds (cosine similarity of English claim embeddings) ---
GROUP_CANDIDATE_MIN = float(os.getenv("GROUP_CANDIDATE_MIN", "0.78"))  # below: new group, no LLM call
GROUP_AUTO_JOIN = float(os.getenv("GROUP_AUTO_JOIN", "0.93"))  # above: join, no LLM call
GROUP_TOP_K = 3
NEAR_DUP_RATIO = float(os.getenv("NEAR_DUP_RATIO", "90"))  # rapidfuzz ratio for "near-identical"

# --- Web ---
APP_USERNAME = os.getenv("APP_USERNAME", "admin")
APP_PASSWORD_HASH = os.getenv("APP_PASSWORD_HASH", "")
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")

# --- Collector ---
X_PROFILE_DIR = DATA_DIR / "x_profile"
TOPICS_FILE = ROOT / "config" / "topics.yaml"
