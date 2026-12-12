"""PDF report. HTML (Jinja) + inline SVG charts, rendered with WeasyPrint (server, Linux) or headless
Chromium via Playwright (collector machine). Both shape Devanagari correctly given a Devanagari font
(Noto Sans Devanagari on the server, Nirmala UI / Noto on Windows)."""
from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select

from ..db import Analysis, ClaimGroup, Post, SessionLocal, Topic, TopicPost

HERE = Path(__file__).parent
env = Environment(loader=FileSystemLoader(HERE), autoescape=select_autoescape(["html"]))
LANG = {"en": "English", "hi": "Hindi", "hinglish": "Hinglish", "other": "Other"}
SUP, DEN, OTH, ACC = "#d1495b", "#2a9d8f", "#8d99ae", "#1f6feb"


def svg_stacked_bars(items: list[tuple[str, int, int, int]], width=680) -> str:
    """items: (label, supports, denies, other). Horizontal stacked bars."""
    if not items:
        return ""
    row, lab_w = 26, 270
    h = row * len(items) + 30
    mx = max(s + d + o for _, s, d, o in items) or 1
    sc = (width - lab_w - 40) / mx
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" font-size="11">']
    for i, (lab, s, d, o) in enumerate(items):
        y = i * row + 4
        out.append(f'<text x="{lab_w - 6}" y="{y + 14}" text-anchor="end">{escape(lab[:46])}</text>')
        x = lab_w
        for v, c in ((s, SUP), (d, DEN), (o, OTH)):
            if v:
                out.append(f'<rect x="{x:.1f}" y="{y}" width="{v * sc:.1f}" height="18" fill="{c}"/>')
                x += v * sc
        out.append(f'<text x="{x + 4:.1f}" y="{y + 14}">{s + d + o}</text>')
    ly = h - 10
    for j, (n, c) in enumerate((("supports", SUP), ("denies", DEN), ("neutral/unclear", OTH))):
        out.append(f'<rect x="{lab_w + j * 120}" y="{ly - 9}" width="10" height="10" fill="{c}"/>'
                   f'<text x="{lab_w + j * 120 + 14}" y="{ly}">{n}</text>')
    out.append("</svg>")
    return "".join(out)


def svg_spread(series: list[tuple[str, list[tuple[str, int]]]], width=680, height=230) -> str:
    """Cumulative posts over time for several claims. series: (label, [(date, cumulative)])."""
    dates = sorted({d for _, pts in series for d, _ in pts})
    if not dates:
        return ""
    mx = max((c for _, pts in series for _, c in pts), default=1) or 1
    l, r, t, b = 40, 170, 10, 40
    W, H = width - l - r, height - t - b
    xi = {d: (l + (W * i / max(len(dates) - 1, 1))) for i, d in enumerate(dates)}
    pal = [ACC, SUP, DEN, "#e9a23b", "#6f42c1", "#344054"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-size="10">',
           f'<line x1="{l}" y1="{t + H}" x2="{l + W}" y2="{t + H}" stroke="#999"/>',
           f'<line x1="{l}" y1="{t}" x2="{l}" y2="{t + H}" stroke="#999"/>',
           f'<text x="{l - 4}" y="{t + 8}" text-anchor="end">{mx}</text><text x="{l - 4}" y="{t + H}" text-anchor="end">0</text>',
           f'<text x="{l}" y="{t + H + 14}">{dates[0]}</text>',
           f'<text x="{l + W}" y="{t + H + 14}" text-anchor="end">{dates[-1]}</text>']
    for k, (lab, pts) in enumerate(series):
        c = pal[k % len(pal)]
        filled, last = [], 0
        m = dict(pts)
        for d in dates:
            last = m.get(d, last)
            if d >= pts[0][0]:
                filled.append(f"{xi[d]:.1f},{t + H - H * last / mx:.1f}")
        if len(filled) == 1:
            x, y = filled[0].split(",")
            out.append(f'<circle cx="{x}" cy="{y}" r="3" fill="{c}"/>')
        out.append(f'<polyline points="{" ".join(filled)}" fill="none" stroke="{c}" stroke-width="2"/>')
        out.append(f'<rect x="{l + W + 10}" y="{t + k * 16}" width="10" height="10" fill="{c}"/>'
                   f'<text x="{l + W + 24}" y="{t + k * 16 + 9}">{escape(lab[:26])}</text>')
    out.append("</svg>")
    return "".join(out)


def build_context(slugs: list[str] | None) -> dict:
    s = SessionLocal()
    try:
        q = select(Topic).order_by(Topic.id)
        if slugs:
            q = q.where(Topic.slug.in_(slugs))
        topics = []
        for t in s.execute(q).scalars():
            n_posts = s.query(TopicPost).filter(TopicPost.topic_id == t.id).count()
            rows = s.execute(select(Post, Analysis).join(Analysis, Analysis.post_id == Post.id)
                             .where(Analysis.topic_id == t.id)).all()
            groups = s.execute(select(ClaimGroup).where(ClaimGroup.topic_id == t.id)).scalars().all()
            groups = [g for g in groups if g.stats]  # skip claims whose run has not finished
            groups = sorted(groups, key=lambda g: (-(g.stats or {}).get("n_posts", 0),
                                                   -(g.stats or {}).get("engagement", 0)))
            top = groups[:6]
            gp = {}
            for g in top:
                gr = [(p, a) for p, a in rows if a.group_id == g.id]
                gr.sort(key=lambda r: r[0].created_at)
                sup = sorted([r for r in gr if r[1].stance == "supports"], key=lambda r: -r[0].engagement)[:3]
                den = sorted([r for r in gr if r[1].stance == "denies"], key=lambda r: -r[0].engagement)[:3]
                gp[g.id] = {"earliest": gr[0] if gr else None, "sup": sup, "den": den}
            st_counts = {"supports": 0, "denies": 0, "neutral": 0, "unclear": 0}
            langs: dict[str, int] = {}
            for _, a in rows:
                if a.has_claim:
                    st_counts[a.stance] = st_counts.get(a.stance, 0) + 1
                langs[a.language] = langs.get(a.language, 0) + 1
            high = sorted([r for r in rows if r[1].risk_level == "high"], key=lambda r: -r[0].engagement)[:8]
            bars = svg_stacked_bars([(g.title, g.stats["stance"].get("supports", 0), g.stats["stance"].get("denies", 0),
                                      g.stats["n_posts"] - g.stats["stance"].get("supports", 0)
                                      - g.stats["stance"].get("denies", 0)) for g in groups[:8]])
            spread = svg_spread([(g.title, [(p["date"], p["cumulative"]) for p in g.stats.get("timeline", [])])
                                 for g in top[:5] if g.stats.get("timeline")])
            dates = [p.created_at for p, _ in rows]
            topics.append({
                "t": t, "n_posts": n_posts, "n_analysed": len(rows), "n_groups": len(groups),
                "n_claims": sum(1 for _, a in rows if a.has_claim), "stance": st_counts,
                "langs": {LANG.get(k, k): v for k, v in langs.items()},
                "evidence_rate": (sum(1 for _, a in rows if a.has_claim and a.evidence_verified) /
                                  max(1, sum(1 for _, a in rows if a.has_claim))),
                "llm_fail": sum(1 for _, a in rows if not a.llm_ok),
                "top": top, "gp": gp, "high": high, "bars": bars, "spread": spread,
                "n_coord": sum(len(g.stats.get("coordination", [])) for g in groups),
                "date_min": min(dates).strftime("%d %b %Y") if dates else "-",
                "date_max": max(dates).strftime("%d %b %Y") if dates else "-",
            })
        return {"topics": topics, "generated": datetime.now().strftime("%d %b %Y %H:%M"), "LANG": LANG}
    finally:
        s.close()


def render_html(slugs: list[str] | None) -> str:
    return env.get_template("report.html").render(**build_context(slugs))


def render_pdf_bytes(slugs: list[str] | None) -> bytes:
    html = render_html(slugs)
    try:
        from weasyprint import HTML  # available in the Docker image
        return HTML(string=html, base_url=str(HERE)).write_pdf()
    except (ImportError, OSError):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page()
            page.set_content(html, wait_until="load")
            pdf = page.pdf(format="A4", print_background=True,
                           margin={"top": "14mm", "bottom": "14mm", "left": "12mm", "right": "12mm"})
            b.close()
            return pdf


def write_report(slugs: list[str] | None, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(render_pdf_bytes(slugs))
    return out
