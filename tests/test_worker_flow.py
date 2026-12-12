"""Web click -> queued job -> worker runs it -> topic page shows the result. Local SQLite only, X and models stubbed."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "worker_test.db"
DB.parent.mkdir(exist_ok=True)
DB.unlink(missing_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
os.environ["DATABASE_URL_UNPOOLED"] = ""  # never reach Neon from a test
sys.path.insert(0, str(ROOT))

from xintel.cli import hash_password  # noqa: E402

os.environ["APP_PASSWORD_HASH"] = hash_password("test-only")
from xintel import config  # noqa: E402

config.APP_PASSWORD_HASH = os.environ["APP_PASSWORD_HASH"]
from xintel import db  # noqa: E402

assert str(db.engine.url).endswith("worker_test.db"), db.engine.url
db.init_db()

from fastapi.testclient import TestClient  # noqa: E402

import xintel.cli  # noqa: E402
import xintel.pipeline.run  # noqa: E402
from xintel import worker  # noqa: E402
from xintel.web.app import app  # noqa: E402

calls = []
xintel.cli.cmd_collect = lambda a: (calls.append(("collect", a.topic, a.per_query)), print("Done: 3 new posts"))
xintel.pipeline.run.analyze_topic = lambda slug, *a, **k: (calls.append(("analyze", slug)), print("[x] done"))

c = TestClient(app)
assert c.post("/login", data={"username": config.APP_USERNAME, "password": "test-only"},
              follow_redirects=False).status_code == 303

r = c.post("/topics/new", data={"name": "FASTag Toll Rules", "queries": "FASTag new rule\nFASTag annual pass",
                                "per_query": "15"}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == "/topic/fastag-toll-rules", r.text
page = c.get("/topic/fastag-toll-rules").text
assert "queued, waiting for the collector" in page and "never connected" in page
assert c.get("/topic/fastag-toll-rules/job").json()["job"]["status"] == "queued"

# second click while a job is queued must not add another job
c.post("/topic/fastag-toll-rules/collect", data={"per_query": "20"})
with db.session_scope() as s:
    assert s.query(db.Job).count() == 1

worker.main(once=True)
assert calls == [("collect", "fastag-toll-rules", 15), ("analyze", "fastag-toll-rules")], calls
st = c.get("/topic/fastag-toll-rules/job").json()
assert st["worker_online"] and st["job"]["status"] == "done", st
assert "Done: 3 new posts" in st["job"]["log"] and "Finished." in st["job"]["log"]
page = c.get("/topic/fastag-toll-rules").text
assert "finished" in page and "Collect &amp; analyse now" in page and "online" in page

# a failing run is reported as failed, and the button queues a new job afterwards
xintel.pipeline.run.analyze_topic = lambda slug, *a, **k: (_ for _ in ()).throw(RuntimeError("Gemini quota"))
c.post("/topic/fastag-toll-rules/collect", data={"per_query": "20"})
worker.main(once=True)
st = c.get("/topic/fastag-toll-rules/job").json()
assert st["job"]["status"] == "failed" and "Gemini quota" in st["job"]["log"], st

db.engine.dispose()
DB.unlink(missing_ok=True)
print("worker flow OK")
