"""Collect public X posts by driving a real Chromium window with the user's own logged-in X session.

How it works:
  * `login()` opens x.com in a persistent browser profile (data/x_profile). The user types their
    own credentials in that window; we only wait for X's session cookie to appear. The password
    never passes through this code.
  * `search()` opens x.com/search for each query and scrolls. Instead of scraping HTML, it listens
    to the SearchTimeline GraphQL responses the page itself receives and parses tweets out of them,
    which gives exact ids, timestamps and engagement counts.
"""
from __future__ import annotations

import random
import re
import time
import urllib.parse
from datetime import datetime
from typing import Callable, Iterator

from .. import config

LOGIN_TIMEOUT_S = 600


def _launch(p, headless: bool = False):
    """Use the installed Edge/Chrome when available (no browser download needed); otherwise
    Playwright's bundled Chromium. Override with X_BROWSER_CHANNEL=chrome|msedge|chromium."""
    import os
    config.X_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    kwargs = dict(user_data_dir=str(config.X_PROFILE_DIR), headless=headless,
                  viewport={"width": 1200, "height": 900}, locale="en-US",
                  args=["--disable-blink-features=AutomationControlled"])
    pref = os.getenv("X_BROWSER_CHANNEL", "")
    channels = [pref] if pref else ["msedge", "chrome", "chromium"]
    last = None
    for ch in channels:
        try:
            if ch == "chromium":
                return p.chromium.launch_persistent_context(**kwargs)
            return p.chromium.launch_persistent_context(channel=ch, **kwargs)
        except Exception as e:  # channel not installed: try the next one
            last = e
    raise last


def _logged_in(ctx) -> bool:
    return any(c["name"] == "auth_token" and "x.com" in c["domain"] for c in ctx.cookies())


def login() -> bool:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = _launch(p)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if _logged_in(ctx):
            print("Already logged in to X in the collector profile.")
            ctx.close()
            return True
        page.goto("https://x.com/i/flow/login")
        print("A browser window is open. Log in to X there yourself; this waits up to 10 minutes...")
        deadline = time.time() + LOGIN_TIMEOUT_S
        while time.time() < deadline:
            if _logged_in(ctx):
                print("Logged in. Session saved to", config.X_PROFILE_DIR)
                time.sleep(2)
                ctx.close()
                return True
            time.sleep(2)
        ctx.close()
        print("Timed out waiting for login.")
        return False


# ---------------------------------------------------------------- parsing

def _walk(obj) -> Iterator[dict]:
    """Yield every tweet-like dict anywhere in a GraphQL payload."""
    if isinstance(obj, dict):
        if obj.get("__typename") == "TweetWithVisibilityResults" and "tweet" in obj:
            yield from _walk(obj["tweet"])
            return
        legacy = obj.get("legacy")
        if isinstance(legacy, dict) and "full_text" in legacy and obj.get("rest_id"):
            yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def parse_tweet(t: dict) -> dict | None:
    legacy = t["legacy"]
    if legacy.get("retweeted_status_result") or legacy.get("full_text", "").startswith("RT @"):
        return None  # pure reposts are not unique posts
    text = legacy.get("full_text", "")
    note = (((t.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}).get("text")
    if note:
        text = note  # long posts: full text lives in note_tweet
    user = (((t.get("core") or {}).get("user_results") or {}).get("result") or {})
    if user.get("__typename") == "UserUnavailable":
        user = {}
    ucore = user.get("core") or {}
    ulegacy = user.get("legacy") or {}
    handle = ucore.get("screen_name") or ulegacy.get("screen_name") or ""
    name = ucore.get("name") or ulegacy.get("name") or ""
    try:
        created = datetime.strptime(legacy["created_at"], "%a %b %d %H:%M:%S %z %Y").replace(tzinfo=None)
    except (KeyError, ValueError):
        return None
    tid = str(t["rest_id"])
    return {
        "id": tid,
        "text": text,
        "author_handle": handle,
        "author_name": name,
        "author_id": str(user.get("rest_id") or legacy.get("user_id_str") or ""),
        "author_followers": _int(ulegacy.get("followers_count")),
        "created_at": created,
        "url": f"https://x.com/{handle or 'i'}/status/{tid}",
        "lang_x": legacy.get("lang", ""),
        "likes": _int(legacy.get("favorite_count")),
        "reposts": _int(legacy.get("retweet_count")),
        "replies": _int(legacy.get("reply_count")),
        "quotes": _int(legacy.get("quote_count")),
        "views": _int((t.get("views") or {}).get("count")),
        "source": "playwright",
    }


# ---------------------------------------------------------------- DOM extraction
# X changes its private API names often; the rendered tweet cards are steadier. This reads every
# <article data-testid="tweet"> on the page.
_DOM_JS = r"""
() => {
  const num = (s) => { if (!s) return 0; const m = s.replace(/,/g,'').match(/([\d.]+)\s*([KkMm]?)/);
    if (!m) return 0; let v = parseFloat(m[1]); if (/k/i.test(m[2])) v*=1e3; if (/m/i.test(m[2])) v*=1e6; return Math.round(v); };
  const lab = (a, id) => { const b = a.querySelector(`[data-testid="${id}"]`); return b ? (b.getAttribute('aria-label')||'') : ''; };
  const out = [];
  for (const a of document.querySelectorAll('article')) {
    // works with or without X's data-testid markers
    if (/reposted/i.test((a.innerText || '').split('\n').slice(0, 2).join(' '))) continue;
    let m = null;
    for (const l of a.querySelectorAll('a[href*="/status/"]')) {
      const mm = (l.getAttribute('href') || '').match(/^\/([A-Za-z0-9_]+)\/status\/(\d+)$/);
      if (mm) { m = mm; break; }
    }
    if (!m) continue;
    const txt = a.querySelector('div[data-testid="tweetText"]') || a.querySelector('div[lang]') || a.querySelector('[lang]');
    let name = '';
    for (const l of a.querySelectorAll(`a[href="/${m[1]}"]`)) { const s = (l.innerText || '').trim(); if (s && !s.startsWith('@')) { name = s.split('\n')[0]; break; } }
    const counts = { replies: 0, reposts: 0, likes: 0, views: 0 };
    a.querySelectorAll('[aria-label]').forEach(e => {
      const s = e.getAttribute('aria-label') || '';
      const re = /([\d][\d,.]*\s*[KkMm]?)\s+(repl|repost|retweet|like|view)/ig; let g;
      while ((g = re.exec(s))) {
        const k = g[2].toLowerCase(); const v = num(g[1]);
        if (k.startsWith('repl')) counts.replies = Math.max(counts.replies, v);
        else if (k.startsWith('repost') || k.startsWith('retweet')) counts.reposts = Math.max(counts.reposts, v);
        else if (k.startsWith('like')) counts.likes = Math.max(counts.likes, v);
        else counts.views = Math.max(counts.views, v);
      }
    });
    const t = a.querySelector('time');
    out.push({ id: m[2], handle: m[1], text: txt ? txt.innerText : '', lang: txt ? (txt.getAttribute('lang') || '') : '',
      name, time: t ? t.getAttribute('datetime') : null, ...counts });
  }
  return out;
}
"""
# keep English, Hindi and Hinglish; drop posts X tags as other languages
_OTHER_LANGS = {"ml", "ta", "te", "kn", "bn", "mr", "gu", "pa", "ur", "or", "ne", "si", "ar", "fr", "es", "de",
                "pt", "ja", "ko", "zh", "ru", "it", "id", "tr", "fa", "th"}


_SHOW_MORE = re.compile(r"\s*(Show more|और दिखाएं|Show translation)\s*$")


def strip_show_more(text: str) -> str:
    """Search results truncate long posts; the button label ends up in innerText."""
    prev = None
    while prev != text:
        prev, text = text, _SHOW_MORE.sub("", text)
    return text


def _snowflake_time(tweet_id: str) -> datetime:
    """X ids are snowflakes: the top bits are milliseconds since 2010-11-04 (exact post time, UTC)."""
    ms = (int(tweet_id) >> 22) + 1288834974657
    return datetime.utcfromtimestamp(ms / 1000)


def _from_dom(page) -> list[dict]:
    out = []
    for d in page.evaluate(_DOM_JS):
        if not d["text"].strip() or d["lang"] in _OTHER_LANGS:
            continue
        created = _snowflake_time(d["id"])
        if d.get("time"):
            try:
                created = datetime.fromisoformat(d["time"].replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                pass
        out.append({"id": d["id"], "text": strip_show_more(d["text"]), "author_handle": d["handle"], "author_name": d["name"],
                    "author_id": "", "author_followers": 0, "created_at": created,
                    "url": f"https://x.com/{d['handle']}/status/{d['id']}", "lang_x": d["lang"],
                    "likes": d["likes"], "reposts": d["reposts"], "replies": d["replies"], "quotes": 0,
                    "views": d["views"], "source": "playwright-dom"})
    return out


# ---------------------------------------------------------------- search

def search(queries: list[str], per_query: int = 40, on_batch: Callable[[str, list[dict]], None] | None = None,
           tabs: tuple[str, ...] = ("top", "live"), max_scrolls: int = 25, headless: bool = False) -> int:
    """Run each query on X search (Top and Latest tabs), calling on_batch(query, posts) as posts arrive."""
    from playwright.sync_api import sync_playwright

    total = 0
    with sync_playwright() as p:
        ctx = _launch(p, headless=headless)
        if not _logged_in(ctx):
            ctx.close()
            raise SystemExit("Not logged in to X. Run:  python -m xintel login")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        buffer: list[dict] = []

        def on_response(resp):
            if "SearchTimeline" not in resp.url:
                return
            try:
                payload = resp.json()
            except Exception:
                return
            for t in _walk(payload):
                post = parse_tweet(t)
                if post:
                    buffer.append(post)

        page.on("response", on_response)

        for q in queries:
            for tab in tabs:
                seen: set[str] = set()
                url = "https://x.com/search?" + urllib.parse.urlencode({"q": q, "src": "typed_query", "f": tab})
                print(f"  [{tab}] {q}")
                buffer.clear()
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_timeout(3500)
                stale = 0
                for _ in range(max_scrolls):
                    # API payloads when X still sends them, plus the rendered cards (always)
                    try:
                        buffer.extend(_from_dom(page))
                    except Exception as e:
                        print("      (DOM read failed:", str(e)[:80], ")")
                    uniq = {}
                    for b in buffer:
                        if b.get("lang_x") not in _OTHER_LANGS:
                            uniq.setdefault(b["id"], b)
                    buffer[:] = list(uniq.values())
                    new = [b for b in buffer if b["id"] not in seen]
                    buffer.clear()
                    for b in new:
                        seen.add(b["id"])
                    if new and on_batch:
                        on_batch(q, new)
                        total += len(new)
                    stale = 0 if new else stale + 1
                    if len(seen) >= per_query or stale >= 3:
                        break
                    page.mouse.wheel(0, 4000)
                    page.wait_for_timeout(random.randint(1800, 3000))
                print(f"      got {len(seen)} posts")
                page.wait_for_timeout(random.randint(2000, 4000))
        ctx.close()
    return total
