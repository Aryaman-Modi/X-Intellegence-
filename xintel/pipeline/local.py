"""Local models (CPU, no rate limits) that do the per-post work.

* Embeddings: intfloat/multilingual-e5-base. Puts English, Hindi (and to a lesser degree Hinglish)
  paraphrases and translations of the same statement close together.
* NLI: MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7. For a post (premise) and a
  claim sentence (hypothesis) it gives P(entailment), P(contradiction): that is both "is this post
  about this claim?" and its stance (entails = supports, contradicts = denies). Also used zero-shot
  for sentiment.
Models load lazily once per process and are cached by Hugging Face on disk.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

import numpy as np

EMB_MODEL = os.getenv("LOCAL_EMBED_MODEL", "intfloat/multilingual-e5-base")
NLI_MODEL = os.getenv("LOCAL_NLI_MODEL", "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7")
_URL = re.compile(r"https?://\S+")


@lru_cache(maxsize=1)
def _emb():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(EMB_MODEL, device="cpu")


@lru_cache(maxsize=1)
def _nli():
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(NLI_MODEL)
    model = AutoModelForSequenceClassification.from_pretrained(NLI_MODEL).eval()
    labels = {v.lower(): k for k, v in model.config.id2label.items()}
    torch.set_grad_enabled(False)
    return tok, model, labels["entailment"], labels["contradiction"]


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", _URL.sub(" ", text or "")).strip()


def embed(texts: list[str], batch_size: int = 32) -> np.ndarray:
    """Unit-normalised embeddings, shape (n, 768)."""
    if not texts:
        return np.zeros((0, 768), dtype=np.float32)
    return _emb().encode([f"query: {clean(t)}" for t in texts], batch_size=batch_size,
                         normalize_embeddings=True, show_progress_bar=False)


def nli(pairs: list[tuple[str, str]], batch_size: int = 16) -> list[tuple[float, float]]:
    """For (premise, hypothesis) pairs return (P(entailment), P(contradiction))."""
    if not pairs:
        return []
    import torch
    tok, model, ent, con = _nli()
    out: list[tuple[float, float]] = []
    for i in range(0, len(pairs), batch_size):
        chunk = pairs[i:i + batch_size]
        enc = tok([clean(p) for p, _ in chunk], [h for _, h in chunk], truncation=True, max_length=320,
                  padding=True, return_tensors="pt")
        probs = torch.softmax(model(**enc).logits, dim=-1).numpy()
        out += [(float(r[ent]), float(r[con])) for r in probs]
    return out


SENT_HYP = {"positive": "The author of this text feels positive.",
            "negative": "The author of this text feels negative, angry or worried.",
            "neutral": "This text is neutral and factual."}


def sentiment(texts: list[str]) -> list[str]:
    labs = list(SENT_HYP)
    scores = nli([(t, SENT_HYP[l]) for t in texts for l in labs])
    out = []
    for i in range(len(texts)):
        ent = [scores[i * len(labs) + j][0] for j in range(len(labs))]
        k = int(np.argmax(ent))
        out.append(labs[k] if ent[k] >= 0.5 else "neutral")  # weak signal -> neutral
    return out


_SPLIT = re.compile(r"(?<=[.!?।|])\s+|\n+")


def best_sentence(text: str, claim_vec: np.ndarray) -> str:
    """Evidence quote: the sentence of the post closest to the claim. A substring of the post by
    construction (verified again in code afterwards)."""
    parts = [p.strip() for p in _SPLIT.split(_URL.sub(" ", text or "")) if len(p.strip()) >= 12]
    if not parts:
        return clean(text)[:280]
    if len(parts) == 1:
        return parts[0][:280]
    sims = embed(parts) @ claim_vec
    return parts[int(np.argmax(sims))][:280]
