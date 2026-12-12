"""Command line: python -m xintel <command>"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import os
import sys
from pathlib import Path

from sqlalchemy import func, select


def hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 240_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def cmd_status(_):
    from .db import Analysis, ClaimGroup, Topic, TopicPost, session_scope
    with session_scope() as s:
        for t in s.execute(select(Topic).order_by(Topic.id)).scalars():
            n = s.scalar(select(func.count()).select_from(TopicPost).where(TopicPost.topic_id == t.id))
            a = s.scalar(select(func.count()).select_from(Analysis).where(Analysis.topic_id == t.id))
            g = s.scalar(select(func.count()).select_from(ClaimGroup).where(ClaimGroup.topic_id == t.id))
            print(f"{t.slug:<20} posts={n:<5} analysed={a:<5} claim_groups={g}")


def cmd_collect(args):
    from .collector import x_playwright
    from .collector.store import upsert_posts
    from .db import Topic, session_scope
    with session_scope() as s:
        t = s.scalar(select(Topic).where(Topic.slug == args.topic))
        if not t:
            sys.exit(f"Unknown topic {args.topic}. Add it to config/topics.yaml and run: python -m xintel topics sync")
        queries = list(t.queries or [])
    if args.query:
        queries = args.query
    stats = {"new": 0, "updated": 0}

    def on_batch(q, posts):
        n, u = upsert_posts(args.topic, posts, q)
        stats["new"] += n
        stats["updated"] += u

    print(f"Collecting '{args.topic}' with {len(queries)} queries")
    x_playwright.search(queries, per_query=args.per_query, on_batch=on_batch, headless=args.headless)
    print(f"Done: {stats['new']} new posts, {stats['updated']} already stored (engagement refreshed)")


def main(argv=None):
    from .db import init_db
    p = argparse.ArgumentParser(prog="xintel", description="X claim intelligence")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create tables and load config/topics.yaml")
    sub.add_parser("login", help="open a browser to log in to X once (you type your own password)")
    t = sub.add_parser("topics", help="topic config")
    t.add_argument("action", choices=["sync", "list"])
    c = sub.add_parser("collect", help="collect posts for a topic from X")
    c.add_argument("--topic", required=True)
    c.add_argument("--per-query", type=int, default=40)
    c.add_argument("--query", action="append", help="override the topic's queries (repeatable)")
    c.add_argument("--headless", action="store_true")
    a = sub.add_parser("analyze", help="run the LLM pipeline on new posts of a topic")
    a.add_argument("--topic", required=True)
    a.add_argument("--limit", type=int)
    a.add_argument("--regroup", action="store_true", help="drop groups and re-group (uses cached LLM output)")
    r = sub.add_parser("run", help="collect + analyze")
    r.add_argument("--topic", required=True)
    r.add_argument("--per-query", type=int, default=40)
    r.add_argument("--headless", action="store_true")
    r.add_argument("--query", action="append")
    i = sub.add_parser("import", help="import posts from JSON/CSV")
    i.add_argument("--topic", required=True)
    i.add_argument("file", type=Path)
    e = sub.add_parser("export", help="export a topic's posts to JSON")
    e.add_argument("--topic", required=True)
    e.add_argument("file", type=Path)
    rep = sub.add_parser("report", help="write the PDF report")
    rep.add_argument("--topic", action="append", help="topic slug (repeatable); default all")
    rep.add_argument("--out", type=Path, default=Path("reports/report.pdf"))
    w = sub.add_parser("worker", help="run collect + analyse jobs queued from the web app (keep it running)")
    w.add_argument("--headless", action="store_true")
    w.add_argument("--once", action="store_true", help="run queued jobs, then exit")
    sub.add_parser("status", help="counts per topic")
    sub.add_parser("hash-password", help="make APP_PASSWORD_HASH for the web login")
    ev = sub.add_parser("eval", help="run accuracy evaluation on the labelled set")
    ev.add_argument("--gold", type=Path, default=Path("eval/gold.jsonl"))
    td = sub.add_parser("teardown", help="DELETE all collected data (end of the 14 days)")
    td.add_argument("--yes", action="store_true")

    args = p.parse_args(argv)
    if args.cmd != "hash-password":
        init_db()

    if args.cmd == "init":
        from .collector.store import sync_topics
        print("Topics:", ", ".join(sync_topics()))
    elif args.cmd == "login":
        from .collector import x_playwright
        x_playwright.login()
    elif args.cmd == "topics":
        from .collector.store import sync_topics
        if args.action == "sync":
            print("Synced:", ", ".join(sync_topics()))
        cmd_status(args)
    elif args.cmd == "collect":
        cmd_collect(args)
    elif args.cmd == "analyze":
        from .pipeline.run import analyze_topic
        analyze_topic(args.topic, args.limit, args.regroup)
    elif args.cmd == "run":
        cmd_collect(args)
        from .pipeline.run import analyze_topic
        analyze_topic(args.topic)
    elif args.cmd == "import":
        from .collector.store import import_file
        n, u = import_file(args.topic, args.file)
        print(f"Imported: {n} new, {u} already stored")
    elif args.cmd == "export":
        from .collector.store import export_topic
        print(f"Exported {export_topic(args.topic, args.file)} posts")
    elif args.cmd == "report":
        from .report.pdf import write_report
        out = write_report(args.topic, args.out)
        print("Wrote", out)
    elif args.cmd == "worker":
        from .worker import main as worker_main
        try:
            worker_main(headless=args.headless, once=args.once)
        except KeyboardInterrupt:
            print("Worker stopped.")
    elif args.cmd == "status":
        cmd_status(args)
    elif args.cmd == "hash-password":
        pw = getpass.getpass("Password for the web app: ")
        print("APP_PASSWORD_HASH=" + hash_password(pw))
    elif args.cmd == "eval":
        import subprocess
        subprocess.run([sys.executable, "-m", "eval.evaluate", str(args.gold)], check=False)
    elif args.cmd == "teardown":
        if not args.yes:
            sys.exit("This deletes ALL collected posts and analyses. Re-run with --yes to confirm.")
        from .db import Base, engine
        Base.metadata.drop_all(engine)
        print("All tables dropped.")


if __name__ == "__main__":
    main()
