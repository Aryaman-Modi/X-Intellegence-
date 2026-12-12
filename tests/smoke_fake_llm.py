"""Exercise the full pipeline + web + PDF with a fake LLM (no API key needed).
    python tests/smoke_fake_llm.py
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DB = ROOT / "data" / "smoke.db"
if DB.exists():
    DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
os.environ["DATABASE_URL_UNPOOLED"] = ""  # config prefers this one; never let the smoke test reach Neon

from xintel import config  # noqa: E402

if not config.DATABASE_URL.startswith("sqlite") or "smoke.db" not in config.DATABASE_URL:
    sys.exit(f"Refusing to run: smoke test would not use data/smoke.db")
from xintel.pipeline import llm  # noqa: E402

GOLD = {g["text"]: g for g in map(json.loads, (ROOT / "eval/gold.jsonl").read_text(encoding="utf-8").splitlines())}


def fake_generate(system, prompt, **kw):
    if "results" in system:
        res = []
        for pid, text in re.findall(r'<post id="(p\d+)">(.*?)</post>', prompt, re.S):
            import html
            g = GOLD.get(html.unescape(text), {})
            has = g.get("group", "none") != "none"
            res.append({"id": pid, "language": g.get("language", "en"), "has_claim": has,
                        "claim": g.get("group", "").replace("_", " ") if has else "", "stance": g.get("stance", "unclear"),
                        "sentiment": "negative", "risk_level": "high" if has else "none", "risk_reason": "test",
                        "entities": [{"name": "NPCI", "type": "org"}], "evidence_quote": html.unescape(text)[:30]})
        return json.dumps({"results": res})
    if '"clusters"' in system:
        import html
        out = []
        for cid, body in re.findall(r'<cluster id="(c\d+)"[^>]*>(.*?)</cluster>', prompt, re.S):
            first = html.unescape(re.findall(r"<post>(.*?)</post>", body, re.S)[0])
            g = next((v for k, v in GOLD.items() if k[:300] == first[:300]), {})
            ok = g.get("group", "none") != "none"
            out.append({"id": cid, "is_claim": ok, "claim": g.get("group", "").replace("_", " ")})
        return json.dumps({"clusters": out})
    if "groups" in system:
        ids = re.findall(r'<group id="(g\d+)"', prompt)
        return json.dumps({"groups": [{"id": i, "title": "T " + i, "summary": "S", "risk_level": "high",
                                       "risk_reason": "r", "needs_human_verification": True} for i in ids]})
    return json.dumps({"summary": "Executive summary placeholder."})


def fake_embed(texts, dim=768):
    out = []
    for t in texts:
        h = hashlib.sha256(t.encode()).digest()
        v = [((h[i % 32] / 255) - 0.5) for i in range(16)]
        n = sum(x * x for x in v) ** 0.5
        out.append([x / n for x in v])
    return out


llm.generate = fake_generate  # modules call llm.generate via the module, so this patches all of them
llm.embed = fake_embed

from eval.evaluate import run_eval  # noqa: E402

run_eval(ROOT / "eval/gold.jsonl", write=False)

from fastapi.testclient import TestClient  # noqa: E402
from xintel.web import app as webapp  # noqa: E402

c = TestClient(webapp.app)
webapp.check_password = lambda pw: True
r = c.post("/login", data={"username": webapp.config.APP_USERNAME, "password": "x", "next": "/"})
assert r.status_code == 200, r.status_code
for url in ["/", "/?q=UPI", "/topic/eval-upi", "/topic/eval-upi?stance=supports&lang=hi", "/claim/1"]:
    r = c.get(url)
    assert r.status_code == 200, (url, r.status_code, r.text[:500])
    print("OK", url, len(r.text))
r = c.get("/topic/eval-upi/report.pdf")
assert r.status_code == 200 and r.content[:4] == b"%PDF", r.status_code
(ROOT / "data" / "smoke.pdf").write_bytes(r.content)
print("PDF OK", len(r.content))
