"""Thin Gemini wrapper: rate limiting, retries, JSON parsing and a persistent cache.

Every generate/embed call is cached in the llm_cache table keyed by a hash of
(kind, model, prompt version, system prompt, input), so re-running analysis costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time

from .. import config
from ..db import LLMCache, session_scope

_lock = threading.Lock()
_last_call = 0.0
_client = None
_thinking_supported = True


class LLMError(RuntimeError):
    pass


def _get_client():
    global _client
    if _client is None:
        if not config.GEMINI_API_KEY:
            raise LLMError("GEMINI_API_KEY is not set. Put it in .env")
        from google import genai
        _client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _client


def _throttle() -> None:
    global _last_call
    with _lock:
        gap = 60.0 / max(config.LLM_RPM, 1)
        wait = _last_call + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()


def _key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


_mem: dict[str, str] = {}


def _cache_get(key: str) -> str | None:
    if key in _mem:
        return _mem[key]
    try:
        with session_scope() as s:
            row = s.get(LLMCache, key)
            return row.response if row else None
    except Exception:
        return None


def _cache_put(key: str, kind: str, value: str) -> None:
    """Never let a cache write lose a result: keep it in memory, persist best-effort (SQLite may be
    locked by the caller's open transaction; it is retried at the end via flush_cache())."""
    _mem[key] = value
    _pending[key] = (kind, value)
    try:
        with session_scope() as s:
            if not s.get(LLMCache, key):
                s.add(LLMCache(key=key, kind=kind, response=value))
        _pending.pop(key, None)
    except Exception:
        pass


_pending: dict[str, tuple[str, str]] = {}


def flush_cache() -> None:
    for key, (kind, value) in list(_pending.items()):
        try:
            with session_scope() as s:
                if not s.get(LLMCache, key):
                    s.add(LLMCache(key=key, kind=kind, response=value))
            _pending.pop(key, None)
        except Exception:
            pass


def _with_retries(fn, what: str):
    delay = 15.0
    for attempt in range(6):
        _throttle()
        try:
            return fn()
        except Exception as e:  # google.genai.errors.APIError and network errors
            msg = str(e)
            code = getattr(e, "code", None)
            retryable = code in (429, 500, 502, 503, 504) or "RESOURCE_EXHAUSTED" in msg or "UNAVAILABLE" in msg
            daily = "PerDay" in msg or "per day" in msg.lower()
            if not retryable or attempt == 5 or daily or code == 404:
                raise LLMError(f"{what} failed: {msg[:300]}") from e
            m = re.search(r"retry in ([\d.]+)s", msg) or re.search(r"'retryDelay': '(\d+)s'", msg)
            sleep = float(m.group(1)) + 1 if m else delay
            print(f"    rate limited / unavailable, waiting {sleep:.0f}s ...")
            time.sleep(sleep)
            delay = min(delay * 2, 120)


def generate(system: str, prompt: str, *, model: str | None = None, kind: str = "gen", use_cache: bool = True) -> str:
    """Return raw model text (JSON mode). Cached. Falls back to the other configured model when one
    model's quota is exhausted, so a run never dies on a free-tier limit."""
    model = model or config.LLM_MODEL
    chain = [model] + [m for m in (config.LLM_SUMMARY_MODEL, config.LLM_MODEL) if m != model]
    key = _key(kind, config.PROMPT_VERSION, system, prompt)
    if use_cache and (hit := _cache_get(key)) is not None:
        return hit
    last: Exception | None = None
    for m in chain:
        try:
            text = _generate_once(system, prompt, m)
            if use_cache:
                _cache_put(key, kind, text)
            return text
        except LLMError as e:
            print(f"    {m} unavailable ({str(e)[:120]}); trying next model")
            last = e
    raise last or LLMError("no model available")


def _generate_once(system: str, prompt: str, model: str) -> str:
    from google.genai import types

    def call():
        global _thinking_supported
        kwargs = dict(system_instruction=system, response_mime_type="application/json", temperature=0.0)
        if _thinking_supported and "2.5" in model:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0 if "flash" in model else 128)
        elif _thinking_supported and model.startswith("gemini-3"):
            try:
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="low")
            except Exception:
                _thinking_supported = False
        try:
            r = _get_client().models.generate_content(
                model=model, contents=prompt, config=types.GenerateContentConfig(**kwargs))
        except Exception as e:
            if "thinking" in str(e).lower() and "thinking_config" in kwargs:
                _thinking_supported = False
                kwargs.pop("thinking_config")
                r = _get_client().models.generate_content(
                    model=model, contents=prompt, config=types.GenerateContentConfig(**kwargs))
            else:
                raise
        return r.text or ""

    return _with_retries(call, f"generate({model})")


def parse_json(text: str):
    """Parse model output that should be JSON; tolerate code fences and leading chatter."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", t, re.S)
        if m:
            return json.loads(m.group(1))
        raise


def embed(texts: list[str], dim: int = 768) -> list[list[float]]:
    """Embed texts (cached individually), unit-normalised."""
    out: list[list[float] | None] = [None] * len(texts)
    todo: list[int] = []
    keys = [_key("emb", config.EMBED_MODEL, str(dim), t) for t in texts]
    for i, k in enumerate(keys):
        hit = _cache_get(k)
        if hit is not None:
            out[i] = json.loads(hit)
        else:
            todo.append(i)
    from google.genai import types
    for start in range(0, len(todo), 50):
        chunk = todo[start:start + 50]

        def call(chunk=chunk):
            return _get_client().models.embed_content(
                model=config.EMBED_MODEL, contents=[texts[i] for i in chunk],
                config=types.EmbedContentConfig(task_type="SEMANTIC_SIMILARITY", output_dimensionality=dim))

        r = _with_retries(call, "embed")
        for i, e in zip(chunk, r.embeddings):
            v = list(e.values)
            n = sum(x * x for x in v) ** 0.5 or 1.0
            v = [round(x / n, 6) for x in v]
            out[i] = v
            _cache_put(keys[i], "emb", json.dumps(v))
    return [v or [] for v in out]
