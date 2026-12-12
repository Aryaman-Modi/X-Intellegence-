"""Web dashboard: FastAPI + Jinja templates + Chart.js. Read-only over the analysed data, behind a login."""
from __future__ import annotations

import hashlib
import hmac
import re
from collections import Counter
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from starlette.middleware.sessions import SessionMiddleware

from .. import config
from ..db import Analysis, ClaimGroup, Job, Post, SessionLocal, Topic, TopicPost, WorkerBeat, init_db, utcnow

HERE = Path(__file__).parent
app = FastAPI(title="X Claim Intelligence", docs_url=None, redoc_url=None)
app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, max_age=7 * 24 * 3600,
                   same_site="lax", https_only=False)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}
LANG_NAMES = {"en": "English", "hi": "Hindi", "hinglish": "Hinglish", "other": "Other"}
templates.env.globals.update(LANG_NAMES=LANG_NAMES)


@app.on_event("startup")
def _startup():
    init_db()


def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


class NotLoggedIn(Exception):
    pass


@app.exception_handler(NotLoggedIn)
def _to_login(request: Request, _exc):
    return RedirectResponse(f"/login?next={request.url.path}", status_code=303)


def user(request: Request) -> str:
    u = request.session.get("user")
    if not u:
        raise NotLoggedIn()
    return u


def check_password(pw: str) -> bool:
    try:
        _, salt, digest = config.APP_PASSWORD_HASH.split("$")
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 240_000)
    return hmac.compare_digest(dk.hex(), digest)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/"):
    return templates.TemplateResponse(request, "login.html", {"next": next, "error": None})


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/")):
    if hmac.compare_digest(username, config.APP_USERNAME) and check_password(password):
        request.session["user"] = username
        return RedirectResponse(next if next.startswith("/") else "/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"next": next, "error": "Wrong username or password"},
                                      status_code=401)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ------------------------------------------------------------------ helpers

def topic_overview(s, t: Topic) -> dict:
    n_posts = s.scalar(select(func.count()).select_from(TopicPost).where(TopicPost.topic_id == t.id)) or 0
    rows = s.execute(select(Analysis.language, Analysis.stance, Analysis.risk_level, Analysis.has_claim)
                     .where(Analysis.topic_id == t.id)).all()
    n_groups = s.scalar(select(func.count()).select_from(ClaimGroup).where(ClaimGroup.topic_id == t.id)) or 0
    return {
        "n_posts": n_posts, "n_analysed": len(rows), "n_groups": n_groups,
        "n_claims": sum(1 for r in rows if r.has_claim),
        "languages": Counter(r.language for r in rows),
        "stance": Counter(r.stance for r in rows if r.has_claim),
        "risk": Counter(r.risk_level for r in rows),
        "n_high": sum(1 for r in rows if r.risk_level == "high"),
    }


def daily_counts(s, topic_id: int) -> list[dict]:
    rows = s.execute(select(Post.created_at).join(TopicPost, TopicPost.post_id == Post.id)
                     .where(TopicPost.topic_id == topic_id)).scalars().all()
    c = Counter(d.strftime("%Y-%m-%d") for d in rows)
    return [{"date": d, "n": c[d]} for d in sorted(c)]


def top_groups(s, topic_id: int, n: int = 10) -> list[ClaimGroup]:
    gs = s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == topic_id)).scalars().all()
    gs = [g for g in gs if g.stats]  # groups get stats in the last step of a run; skip them until then
    return sorted(gs, key=lambda g: (-(g.stats or {}).get("n_posts", 0), -(g.stats or {}).get("engagement", 0)))[:n]


def posts_query(topic_id: int, q: str = "", lang: str = "", stance: str = "", risk: str = "", group: str = ""):
    stmt = (select(Post, Analysis).join(TopicPost, TopicPost.post_id == Post.id)
            .outerjoin(Analysis, (Analysis.post_id == Post.id) & (Analysis.topic_id == topic_id))
            .where(TopicPost.topic_id == topic_id))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Post.text.ilike(like), Post.author_handle.ilike(like), Analysis.claim_text.ilike(like)))
    if lang:
        stmt = stmt.where(Analysis.language == lang)
    if stance:
        stmt = stmt.where(Analysis.stance == stance)
    if risk:
        stmt = stmt.where(Analysis.risk_level == risk)
    if group == "none":
        stmt = stmt.where(Analysis.group_id.is_(None))
    elif group.isdigit():
        stmt = stmt.where(Analysis.group_id == int(group))
    return stmt


def highlight(text: str, quote: str) -> str:
    from markupsafe import escape
    t = str(escape(text))
    if quote:
        qe = str(escape(quote))
        i = t.lower().find(qe.lower())
        if i >= 0:
            return t[:i] + "<mark>" + t[i:i + len(qe)] + "</mark>" + t[i + len(qe):]
    return t


templates.env.filters["highlight"] = highlight


# ------------------------------------------------------------------ pages

@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = "", u: str = Depends(user), s=Depends(db)):
    topics = s.execute(select(Topic).order_by(Topic.id)).scalars().all()
    if q:
        topics_f = [t for t in topics if q.lower() in (t.name + " " + t.slug + " " + t.description).lower()]
    else:
        topics_f = topics
    cards = [(t, topic_overview(s, t)) for t in topics_f]
    hits = []
    if q:
        like = f"%{q}%"
        hits = s.execute(select(Post, Analysis, Topic).join(Analysis, Analysis.post_id == Post.id)
                         .join(Topic, Topic.id == Analysis.topic_id)
                         .where(or_(Post.text.ilike(like), Analysis.claim_text.ilike(like)))
                         .order_by(Post.likes.desc()).limit(50)).all()
        ghits = s.execute(select(ClaimGroup, Topic).join(Topic, Topic.id == ClaimGroup.topic_id)
                          .where(or_(ClaimGroup.title.ilike(like), ClaimGroup.canonical_claim.ilike(like),
                                     ClaimGroup.summary.ilike(like)))).all()
        ghits = [(g, t) for g, t in ghits if g.stats]
    else:
        ghits = []
    return templates.TemplateResponse(request, "home.html",
                                      {"cards": cards, "q": q, "hits": hits, "ghits": ghits, "user": u})


@app.post("/topics/new")
def new_topic(request: Request, name: str = Form(...), queries: str = Form(...), hints: str = Form(""),
              description: str = Form(""), per_query: int = Form(20), u: str = Depends(user), s=Depends(db)):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "topic"
    if s.scalar(select(Topic).where(Topic.slug == slug)):
        raise HTTPException(400, f"Topic {slug} already exists")
    t = Topic(slug=slug, name=name, description=description,
              queries=[l.strip() for l in queries.splitlines() if l.strip()][:8],
              claim_hints=[l.strip() for l in hints.splitlines() if l.strip()][:8])
    s.add(t)
    s.flush()
    s.add(Job(topic_id=t.id, per_query=max(5, min(per_query, 60)), requested_by=u))
    s.commit()
    return RedirectResponse(f"/topic/{slug}", status_code=303)


def active_job(s, topic_id: int) -> Job | None:
    return s.scalar(select(Job).where(Job.topic_id == topic_id, Job.status.in_(["queued", "running"]))
                    .order_by(Job.id.desc()))


def worker_online(s) -> tuple[bool, int | None]:
    beat = s.get(WorkerBeat, 1)
    if not beat:
        return False, None
    age = int((utcnow() - beat.seen_at).total_seconds())
    return age < 60, age


@app.post("/topic/{slug}/collect")
def collect_now(slug: str, per_query: int = Form(20), u: str = Depends(user), s=Depends(db)):
    t = s.scalar(select(Topic).where(Topic.slug == slug))
    if not t:
        raise HTTPException(404)
    if not active_job(s, t.id):
        s.add(Job(topic_id=t.id, per_query=max(5, min(per_query, 60)), requested_by=u))
        s.commit()
    return RedirectResponse(f"/topic/{slug}", status_code=303)


@app.get("/topic/{slug}/job")
def job_status(slug: str, u: str = Depends(user), s=Depends(db)):
    t = s.scalar(select(Topic).where(Topic.slug == slug))
    if not t:
        raise HTTPException(404)
    j = s.scalar(select(Job).where(Job.topic_id == t.id).order_by(Job.id.desc()))
    online, age = worker_online(s)
    return {"worker_online": online, "worker_seen_s": age,
            "job": None if not j else {"id": j.id, "status": j.status, "stage": j.stage, "log": j.log[-4000:]}}


@app.get("/topic/{slug}", response_class=HTMLResponse)
def topic_page(request: Request, slug: str, q: str = "", lang: str = "", stance: str = "", risk: str = "",
               group: str = "", page: int = 1, u: str = Depends(user), s=Depends(db)):
    t = s.scalar(select(Topic).where(Topic.slug == slug))
    if not t:
        raise HTTPException(404)
    ov = topic_overview(s, t)
    stmt = posts_query(t.id, q, lang, stance, risk, group)
    total = s.scalar(select(func.count()).select_from(stmt.subquery()))
    per = 50
    rows = s.execute(stmt.order_by(Post.created_at.desc()).offset((page - 1) * per).limit(per)).all()
    high = s.execute(select(Post, Analysis).join(Analysis, Analysis.post_id == Post.id)
                     .where(Analysis.topic_id == t.id, Analysis.risk_level == "high")
                     .order_by((Post.likes + Post.reposts).desc()).limit(15)).all()
    groups = top_groups(s, t.id, 12)
    job = s.scalar(select(Job).where(Job.topic_id == t.id).order_by(Job.id.desc()))
    online, seen = worker_online(s)
    chart = {
        "daily": daily_counts(s, t.id),
        "languages": {LANG_NAMES.get(k, k): v for k, v in ov["languages"].items()},
        "stance": dict(ov["stance"]),
        "risk": {k: ov["risk"].get(k, 0) for k in RISK_ORDER},
        "groups": [{"title": g.title[:60], "supports": g.stats.get("stance", {}).get("supports", 0),
                    "denies": g.stats.get("stance", {}).get("denies", 0),
                    "other": g.stats.get("n_posts", 0) - g.stats.get("stance", {}).get("supports", 0)
                    - g.stats.get("stance", {}).get("denies", 0)} for g in groups[:8]],
    }
    return templates.TemplateResponse(request, "topic.html", {
        "t": t, "ov": ov, "rows": rows, "total": total, "page": page, "pages": max(1, -(-total // per)),
        "high": high, "groups": groups, "chart": chart, "user": u,
        "job": job, "worker_online": online, "worker_seen": seen,
        "f": {"q": q, "lang": lang, "stance": stance, "risk": risk, "group": group}})


@app.get("/claim/{gid}", response_class=HTMLResponse)
def claim_page(request: Request, gid: int, u: str = Depends(user), s=Depends(db)):
    g = s.get(ClaimGroup, gid)
    if not g:
        raise HTTPException(404)
    t = s.get(Topic, g.topic_id)
    rows = s.execute(select(Post, Analysis).join(Analysis, Analysis.post_id == Post.id)
                     .where(Analysis.group_id == gid).order_by(Post.created_at)).all()
    by_stance = {"supports": [], "denies": [], "neutral": [], "unclear": []}
    for p, a in rows:
        by_stance.setdefault(a.stance, []).append((p, a))
    posts_by_id = {p.id: (p, a) for p, a in rows}
    coord = [[posts_by_id[i] for i in cl if i in posts_by_id] for cl in (g.stats or {}).get("coordination", [])]
    st = g.stats or {  # the run that created this claim has not finished (or was stopped)
        "n_posts": len(rows), "n_authors": len({p.author_handle for p, _ in rows}),
        "languages": Counter(a.language for _, a in rows), "n_languages": len({a.language for _, a in rows}),
        "engagement": sum(p.engagement for p, _ in rows), "timeline": []}
    return templates.TemplateResponse(request, "claim.html", {
        "g": g, "t": t, "rows": rows, "by_stance": by_stance, "coord": coord, "st": st,
        "earliest": rows[0] if rows else None, "user": u})


@app.get("/topic/{slug}/report.pdf")
def topic_pdf(slug: str, u: str = Depends(user)):
    from ..report.pdf import render_pdf_bytes
    data = render_pdf_bytes([slug])
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{slug}-report.pdf"'})


@app.get("/report.pdf")
def all_pdf(u: str = Depends(user)):
    from ..report.pdf import render_pdf_bytes
    return Response(render_pdf_bytes(None), media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="x-claims-report.pdf"'})
