"""Collector worker: runs on the machine that has the X login.

The hosted web app cannot search X itself (no logged-in browser there), so a click on
"Create topic and collect" / "Collect & analyse now" only queues a Job row in the database.
This loop picks queued jobs up, runs collect + analyse, and streams its log back into the
Job row so the topic page can show progress live.
"""
from __future__ import annotations

import io
import socket
import sys
import threading
import time
import traceback
from types import SimpleNamespace

from sqlalchemy import select, update

from .db import Job, Topic, WorkerBeat, session_scope, utcnow

POLL_S = 5
FLUSH_S = 3
LOG_KEEP = 20_000


class _Tee(io.TextIOBase):
    """Copies everything printed to the console into a buffer the flusher writes to the Job row."""

    def __init__(self, real):
        self.real = real
        self.buf: list[str] = []
        self.lock = threading.Lock()

    def write(self, s):
        self.real.write(s)
        with self.lock:
            self.buf.append(s)
        return len(s)

    def flush(self):
        self.real.flush()

    def text(self) -> str:
        with self.lock:
            return "".join(self.buf)[-LOG_KEEP:]


def _beat() -> None:
    with session_scope() as s:
        b = s.get(WorkerBeat, 1)
        if b:
            b.seen_at = utcnow()
        else:
            s.add(WorkerBeat(id=1, host=socket.gethostname()[:100], seen_at=utcnow()))


def _save(job_id: int, **fields) -> None:
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == job_id).values(**fields))


def _last_line(text: str) -> str:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return lines[-1][:200] if lines else ""


def _claim_next() -> tuple[int, str, int] | None:
    with session_scope() as s:
        j = s.scalar(select(Job).where(Job.status == "queued").order_by(Job.id))
        if not j:
            return None
        got = s.execute(update(Job).where(Job.id == j.id, Job.status == "queued")
                        .values(status="running", started_at=utcnow(), stage="starting")).rowcount
        if not got:
            return None
        slug = s.get(Topic, j.topic_id).slug
        return j.id, slug, j.per_query


def run_job(job_id: int, slug: str, per_query: int, headless: bool = False) -> bool:
    from .cli import cmd_collect
    from .pipeline.run import analyze_topic

    tee = _Tee(sys.stdout)
    stop = threading.Event()

    def flusher():
        while not stop.wait(FLUSH_S):
            try:
                text = tee.text()
                _save(job_id, log=text, stage=_last_line(text))
                _beat()
            except Exception:  # noqa: BLE001 - progress updates must never kill the job
                pass

    th = threading.Thread(target=flusher, daemon=True)
    old = sys.stdout
    sys.stdout = tee
    th.start()
    ok = False
    try:
        print(f"Job {job_id}: collecting '{slug}' from X ({per_query} posts per query)")
        cmd_collect(SimpleNamespace(topic=slug, per_query=per_query, query=None, headless=headless))
        print("Analysing new posts (local models, then Gemini for summaries)")
        analyze_topic(slug)
        print("Finished. Refresh the page to see the claim groups.")
        ok = True
    except (Exception, SystemExit) as e:  # noqa: BLE001
        print(f"FAILED: {e}")
        print("".join(traceback.format_exc(limit=4)))
    finally:
        sys.stdout = old
        stop.set()
        th.join(timeout=5)
        text = tee.text()
        _save(job_id, status="done" if ok else "failed", finished_at=utcnow(), log=text,
              stage="done" if ok else _last_line(text))
    return ok


def main(headless: bool = False, once: bool = False) -> None:
    with session_scope() as s:  # a job left "running" by a crashed or closed worker will never finish
        s.execute(update(Job).where(Job.status == "running")
                  .values(status="failed", stage="collector restarted before the job finished", finished_at=utcnow()))
    print(f"Collector worker online on {socket.gethostname()}. Waiting for jobs from the web app (Ctrl+C to stop).")
    while True:
        try:
            _beat()
            nxt = _claim_next()
        except Exception as e:  # noqa: BLE001 - e.g. Neon waking up; try again next poll
            print(f"database not reachable ({e.__class__.__name__}); retrying")
            nxt = None
        if nxt:
            run_job(*nxt, headless=headless)
            print("Waiting for jobs...")
        elif once:
            return
        else:
            time.sleep(POLL_S)
