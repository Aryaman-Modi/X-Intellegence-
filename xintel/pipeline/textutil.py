"""Language heuristics, text normalisation and evidence-quote verification (all deterministic code)."""
from __future__ import annotations

import re
import unicodedata

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")
_URL = re.compile(r"https?://\S+")
_MENTION = re.compile(r"[@#]\w+")

# Frequent romanised-Hindi function words. A post with enough of these is Hinglish.
_HINGLISH = set("""
hai hain ho hoga hogi honge tha thi the nahi nahin nhi na kya kyu kyun kyon kaise kab kahan
ka ki ke ko se me mein mai main hum tum aap ye yeh wo woh vo is us iska uska unka apna apni
aur bhi sab kuch koi jo jab tab toh to bas sirf bhai yaar abhi kar karo karna karte kiya kiye
raha rahe rahi diya dega denge lega lagega lagta lag gaya gayi chal chalega pe par wala wali
wale sarkar paisa paise matlab accha acha bahut bohot zyada kam log logon dekho dekh sach
jhooth jhoot galat sahi ghotala gadbad kharab nuksan gaadi gadi
""".split())


def heuristic_language(text: str) -> str:
    t = _URL.sub(" ", _MENTION.sub(" ", text))
    dev = len(_DEVANAGARI.findall(t))
    lat = len(_LATIN.findall(t))
    if dev + lat == 0:
        return "other"
    if dev / (dev + lat) > 0.3:
        return "hi"
    words = re.findall(r"[a-z]+", t.lower())
    if not words:
        return "en"
    hits = sum(w in _HINGLISH for w in words)
    # "to", "me", "the" etc. also occur in English, so require a fair share and at least 2 hits
    return "hinglish" if hits >= 2 and hits / len(words) >= 0.18 else "en"


def norm(text: str) -> str:
    """Normalise for comparison: NFC, casefold, unify quotes/dashes, collapse whitespace."""
    t = unicodedata.normalize("NFC", text or "")
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = t.replace("–", "-").replace("—", "-").replace("&amp;", "&")
    return re.sub(r"\s+", " ", t).strip().casefold()


def strip_punct(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\sऀ-ॿ]", " ", t)).strip()


def verify_quote(quote: str, post_text: str) -> tuple[bool, str]:
    """Check in code that the model's evidence quote really occurs in the post.
    Returns (verified, quote_as_it_appears). Whitespace/case/quote-style differences are tolerated;
    a quote that is not in the post at all is rejected."""
    q, p = norm(quote), norm(post_text)
    if len(q) < 4:
        return False, ""
    if q in p:
        i = p.index(q)
        # map back to original casing approximately using normalised original
        orig = re.sub(r"\s+", " ", unicodedata.normalize("NFC", post_text)).strip()
        return True, orig[i:i + len(q)] if norm(orig) == p else quote
    if strip_punct(q) and strip_punct(q) in strip_punct(p):
        return True, quote
    return False, ""


def clean_for_dup(text: str) -> str:
    return strip_punct(norm(_URL.sub(" ", _MENTION.sub(" ", text))))
