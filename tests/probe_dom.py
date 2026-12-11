"""Print the markup X uses for tweet cards on a search page (to fix the DOM selectors)."""
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from playwright.sync_api import sync_playwright  # noqa: E402

from xintel.collector import x_playwright as xp  # noqa: E402

JS = r"""
() => {
  const r = {};
  r.articles = document.querySelectorAll('article').length;
  const ids = {}; document.querySelectorAll('[data-testid]').forEach(e => { const k = e.getAttribute('data-testid'); ids[k] = (ids[k]||0)+1; });
  r.testids = Object.entries(ids).sort((a,b)=>b[1]-a[1]).slice(0,40);
  r.times = document.querySelectorAll('time').length;
  const t = document.querySelector('time');
  if (t) { let n = t; const chain = []; for (let i=0;i<8 && n;i++){ chain.push(n.tagName + (n.getAttribute('data-testid')?'[' + n.getAttribute('data-testid') + ']':'') + (n.getAttribute('role')?'{'+n.getAttribute('role')+'}':'')); n = n.parentElement; } r.timeChain = chain;
    r.timeLink = t.closest('a') ? t.closest('a').getAttribute('href') : null; }
  r.statusLinks = [...document.querySelectorAll('a[href*="/status/"]')].slice(0,5).map(a=>a.getAttribute('href'));
  return r;
}
"""
with sync_playwright() as p:
    ctx = xp._launch(p)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://x.com/search?" + urllib.parse.urlencode({"q": "E20 petrol", "src": "typed_query", "f": "live"}))
    page.wait_for_timeout(9000)
    import json
    print(json.dumps(page.evaluate(JS), indent=1)[:4000])
    print("first article labels:", page.evaluate(
        "() => { const a = document.querySelector('article'); if (!a) return null; return {"
        "labels: [...a.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label')).slice(0, 15),"
        "langs: [...a.querySelectorAll('[lang]')].map(e => e.tagName + ':' + e.getAttribute('lang') + ':' + (e.innerText||'').slice(0, 60))}; }"))
    rows = xp._from_dom(page)
    print("DOM extractor:", len(rows))
    for r in rows[:4]:
        print({k: (str(v)[:70]) for k, v in r.items()})
    ctx.close()
