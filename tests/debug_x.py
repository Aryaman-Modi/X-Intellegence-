"""Debug the X collector: open one search, log GraphQL responses and save a screenshot.
    python tests/debug_x.py [--headless]
"""
import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from playwright.sync_api import sync_playwright  # noqa: E402

from xintel.collector import x_playwright as xp  # noqa: E402

out = Path(__file__).resolve().parent.parent / "data" / "debug"
out.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    ctx = xp._launch(p, headless="--headless" in sys.argv)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    seen = []

    def on_resp(r):
        u = r.url
        if "graphql" in u or "/i/api/" in u:
            name = u.split("?")[0].rsplit("/", 1)[-1]
            info = {"name": name, "status": r.status}
            try:
                body = r.json()
                info["tweets"] = sum(1 for _ in xp._walk(body))
                if "Search" in name:
                    (out / f"{name}.json").write_text(json.dumps(body)[:400000], encoding="utf-8")
            except Exception as e:
                info["err"] = str(e)[:80]
            seen.append(info)

    page.on("response", on_resp)
    page.goto("https://x.com/search?" + urllib.parse.urlencode({"q": '"E20 petrol"', "src": "typed_query", "f": "live"}))
    page.wait_for_timeout(8000)
    page.mouse.wheel(0, 4000)
    page.wait_for_timeout(4000)
    page.screenshot(path=str(out / "search.png"))
    print("URL:", page.url)
    for s in seen:
        print(s)
    ctx.close()
