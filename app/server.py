"""Larkhall Advisor app: Maya's briefing, source drawer, Fiona's approvals, Steamline what-if, what changed.

    python -m engine     # writes out/facts.json and out/flags.json
    python -m app        # http://127.0.0.1:8001

Every number on screen comes from out/facts.json (or a live rerun of engine.scenario) and links to
the rows it was computed from. Flags go to Fiona first; Maya only sees the ones Fiona accepted.
"""
import html
import json
import re
import threading
from datetime import datetime
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from agent import narrator, watcher

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
_lock = threading.Lock()

# Flags Fiona should see first, in this order (matched on key or title).
FIRST = [r"vat-estimate", r"bank change|bank details", r"embedded instructions", r"lcr-1247", r"okonjo", r"stripe dispute"]


# ---------- data ----------
def facts(out=OUT):
    return narrator.load_facts(out)


def flags(out=OUT):
    rows = narrator.load_flags(out)

    def rank(f):
        text = f"{f['key']} {f['title']}".lower()
        hit = next((i for i, p in enumerate(FIRST) if re.search(p, text)), len(FIRST))
        return (hit, f["priority"] != "Hold", f["key"])
    return sorted(rows, key=rank)


def decisions(out=OUT):
    path = Path(out) / "decisions.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def decide(key, decision, note="", out=OUT):
    if decision not in ("accepted", "rejected", "pending"):
        raise ValueError(decision)
    with _lock:
        d = decisions(out)
        d[key] = {"decision": decision, "note": note, "by": "Fiona", "at": datetime.now().isoformat(timespec="seconds")}
        (Path(out) / "decisions.json").write_text(json.dumps(d, indent=2))


def status(key, out=OUT):
    return decisions(out).get(key, {}).get("decision", "pending")


_close = None


def close(reload=False):
    global _close
    if _close is None or reload:
        from engine import base
        base._load_close.cache_clear()
        _close = base.load_close()
    return _close


def data_root():
    return close().data


# ---------- html ----------
CSS = """
body{font:15px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0;color:#1d1d1f;background:#f6f5f2}
header{background:#2b1d14;color:#fff;padding:12px 28px;display:flex;gap:22px;align-items:center}
header b{font-size:17px;margin-right:18px} header a{color:#e9d9c6;text-decoration:none} header a.on{color:#fff;border-bottom:2px solid #d9a066}
main{max-width:980px;margin:24px auto;padding:0 20px} h1{font-size:26px;margin:.2em 0} h2{font-size:18px;margin-top:28px}
.card{background:#fff;border-radius:10px;padding:18px 22px;margin:14px 0;box-shadow:0 1px 3px #0001}
.lead{font-size:18px} a.n{color:#7a3e12;font-weight:600;text-decoration:none;border-bottom:1px dotted #7a3e12}
.tag{display:inline-block;font-size:12px;padding:2px 8px;border-radius:10px;background:#eee;margin-left:6px}
.Hold{background:#fde2e1;color:#9b1c1c}.accepted{background:#dcf5e3;color:#1c6b37}.rejected{background:#eee;color:#666}.pending{background:#fff1d6;color:#8a5a00}
table{border-collapse:collapse;width:100%;font-size:13px} td,th{border-bottom:1px solid #eee;padding:5px 6px;text-align:left;vertical-align:top}
pre{white-space:pre-wrap;background:#faf8f4;padding:10px;border-radius:6px;font-size:12px;max-height:320px;overflow:auto}
input[type=text]{width:70%;padding:9px;font-size:15px;border:1px solid #ccc;border-radius:6px} button{padding:8px 14px;border:0;border-radius:6px;background:#7a3e12;color:#fff;font-size:14px;cursor:pointer}
button.alt{background:#ddd;color:#222} .muted{color:#777;font-size:13px} .ok{color:#1c6b37} .bad{color:#9b1c1c}
.bar{display:flex;gap:3px;align-items:flex-end;height:120px} .bar div{flex:1;background:#d9a066;min-height:1px} .bar div.base{background:#bbb}
"""
NAV = [("/", "Maya's briefing"), ("/fiona", "Fiona's approvals"), ("/steamline", "Steamline what-if"),
       ("/changes", "What changed"), ("/facts", "All facts")]


def page(path, title, body):
    nav = "".join(f'<a href="{h}" class="{"on" if h == path else ""}">{t}</a>' for h, t in NAV)
    return (f"<!doctype html><meta charset=utf-8><title>{esc(title)} · Larkhall Advisor</title><style>{CSS}</style>"
            f"<header><b>Larkhall Advisor</b>{nav}</header><main>{body}</main>")


def linkify(text, cited, fs):
    """Turn each cited fact's formatted value in the text into a link to its source drawer."""
    for fid in sorted(set(cited), key=lambda i: -len(narrator.fmt(fs[i]))):
        shown = narrator.fmt(fs[fid])
        text = text.replace(esc(shown), f'<a class=n href="/fact?id={quote(fid)}" title="{esc(fs[fid]["label"])}">'
                                         f'{esc(shown)}</a>', 1)
    return text


STEPS = [("Operating profit", ["operating_profit"]), ("Cafés paying later", ["debtors"]),
         ("Stripe and market settlement", ["settlement"]), ("Suppliers and payroll timing", ["creditors"]),
         ("VAT", ["vat_accrual", "vat_paid"]), ("Green coffee bought ahead", ["green_coffee"]),
         ("FX and transfer fees", ["fx", "transfer_fees"]), ("Card spend timing", ["card"]),
         ("Espresso grinder", ["capital_spend"]), ("Loan repayments", ["loan_interest", "loan_capital"]),
         ("Items for Fiona to explain", ["london_direct_card", "okonjo_transfer", "market_float"])]


def headline(out=OUT):
    path = Path(out) / "headline.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def waterfall_steps(fs, out=OUT):
    """Profit-to-cash steps for Sep-Nov. Uses headline.json's waterfall if the engine publishes one,
    otherwise adds up the engine's monthly cash_bridge:<month>:<component> facts (each cited)."""
    h = headline(out)
    for key in ("profit_to_cash", "waterfall", "cash_waterfall"):
        rows = h.get(key)
        if isinstance(rows, dict):
            rows = rows.get("steps")
        if isinstance(rows, list) and rows and all(isinstance(r, dict) and "value" in r for r in rows):
            return [(r.get("label", r.get("fact_id", "")), float(r["value"]), [r["fact_id"]] if r.get("fact_id") else
                     list(r.get("facts", []))) for r in rows]
    steps = []
    for label, parts in STEPS:
        ids = [k for k, f in fs.items() if (m := re.fullmatch(r"cash_bridge:\d{4}-\d{2}:([a-z_]+)", k)) and m[1] in parts
               and narrator.is_number(f["value"])]
        if ids:
            steps.append((label, round(sum(fs[i]["value"] for i in ids), 2), sorted(ids)))
    return steps


def waterfall_html(fs):
    steps = waterfall_steps(fs)
    if not steps:
        return ""
    end = fs.get("cash_bridge.movement")
    total = round(sum(v for _, v, _ in steps), 2)
    rows, run = [], 0.0
    lo = min(0.0, min(run := run + v for _, v, _ in steps) if steps else 0.0, end["value"] if end else 0)
    run = 0.0
    hi = max(max(abs(v) for _, v, _ in steps), sum(max(v, 0) for _, v, _ in steps))
    width = 560
    scale = width / (hi - lo or 1)
    for label, v, ids in steps + ([("Change in bank balance", end["value"], ["cash_bridge.movement"])] if end else []):
        final = label == "Change in bank balance"
        start, stop = (0, v) if final or not rows else (run, run + v)
        if not rows and not final:
            start, stop = 0, v
        x0, x1 = sorted((start, stop))
        color = "#7a3e12" if final else "#3c8d5a" if v >= 0 else "#c0563b"
        link = f'/fact?id={quote(ids[0])}' if len(ids) == 1 else f'/facts?ids={quote(",".join(ids))}'
        rows.append(f'<tr><td style="width:230px"><a class=n href="{link}">{esc(label)}</a></td><td style="width:{width}px">'
                    f'<div style="margin-left:{(x0 - lo) * scale:.0f}px;width:{max((x1 - x0) * scale, 2):.0f}px;height:18px;background:{color}"></div></td>'
                    f'<td style="text-align:right;white-space:nowrap">{"+" if v > 0 else "−" if v < 0 else ""}£{abs(v):,.2f}</td></tr>')
        if not final:
            run = stop
    check = ("" if not end or abs(total - end["value"]) < 0.01 else
             f'<p class=bad>Steps add to £{total:,.2f}, not the bank change; the gap is for Fiona.</p>')
    return ('<h2>From profit to cash, Sep–Nov</h2><div class=card><table>' + "".join(rows) + "</table>" + check +
            '<p class=muted>Each bar adds up the engine\'s monthly bridge facts; click a label for the rows.</p></div>')


def briefing_page(query):
    fs = facts()
    paras = narrator.briefing(fs)
    body = ['<p class=muted>Monday briefing · Larkhall Coffee · Sep–Nov 2026</p><h1>Why cash fell while sales grew</h1>']
    for i, p in enumerate(paras):
        body.append(f'<p class="{"lead" if i < 2 else ""}">{linkify(esc(p["text"]), p["facts"], fs)}</p>')
    body.append('<p class=muted>Click any number to see the rows and files it came from.</p>')
    body.append(waterfall_html(fs))
    q = query.get("q", "")
    body.append('<div class=card><form action="/"><b>Ask about your business</b><br><br>'
                f'<input type=text name=q value="{esc(q)}" placeholder="Should I take the Steamline deal?"> '
                '<button>Ask</button></form>')
    if q:
        r = narrator.answer(q, fs)
        body.append(f'<p class=lead>{linkify(esc(r["text"]), r["facts"], fs)}</p>')
        check = ("✓ every number checked against the engine's facts" if not r["rejected"] else
                 f'✓ Claude\'s draft cited numbers not in the facts ({esc(", ".join(r["rejected"]))}) and was rejected; '
                 'showing the checked answer')
        body.append(f'<p class="muted ok">{check} · {esc(r["source"])}</p>')
    body.append("</div>")
    ok = [f for f in flags() if status(f["key"]) == "accepted"]
    body.append("<h2>Signed off by Fiona</h2>")
    if ok:
        body += [f'<div class=card><b>{esc(f["title"])}</b><p>{esc(f["detail"])}</p>{sources_links(f["sources"])}</div>'
                 for f in ok]
    else:
        body.append('<p class=muted>Nothing yet. Issues go to Fiona, your accountant, before they reach you.</p>')
    return page("/", "Briefing", "".join(body))


def sources_links(refs, limit=8):
    links = " ".join(f'<a class=n href="/source?ref={quote(r)}">{esc(r[:8])}</a>' for r in refs[:limit])
    more = f' <span class=muted>+{len(refs) - limit} more</span>' if len(refs) > limit else ""
    return f'<p class=muted>Sources: {links}{more}</p>' if refs else ""


def record_rows(refs, fs, limit=200):
    recs = close().records
    rows = []
    for r in refs[:limit]:
        if r in recs:
            name, loc, text = recs[r]
            rows.append(f'<tr><td><a class=n href="/source?ref={quote(r)}">{esc(r[:10])}</a></td><td>{esc(name)}<br>'
                        f'<span class=muted>{esc(loc)}</span></td><td>{esc((text or "")[:240])}</td></tr>')
        elif r in fs:
            rows.append(f'<tr><td><a class=n href="/fact?id={quote(r)}">{esc(r)}</a></td><td>derived fact</td>'
                        f'<td>{esc(fs[r]["label"])}: {esc(narrator.fmt(fs[r]))}</td></tr>')
        else:
            rows.append(f'<tr><td>{esc(r)}</td><td colspan=2 class=muted>engine-derived reference, no single row</td></tr>')
    more = f'<p class=muted>Showing {limit} of {len(refs)}.</p>' if len(refs) > limit else ""
    return f'<table><tr><th>Record</th><th>File · location</th><th>Content</th></tr>{"".join(rows)}</table>{more}'


def fact_page(query):
    fs = facts()
    f = fs.get(query.get("id", ""))
    if not f:
        return None
    body = (f'<p class=muted>SOURCE DRAWER · {esc(f["id"])}</p><h1>{esc(f["label"])}: {esc(narrator.fmt(f))}</h1>'
            f'<div class=card><b>Period</b> {esc(f["period"])}<br><b>Method</b> <code>{esc(f["method"])}</code></div>'
            f'<h2>{len(f["sources"])} source rows</h2>{record_rows(f["sources"], fs)}')
    return page("", f["label"], body)


def source_page(query):
    ref = query.get("ref", "")
    rec = close().records.get(ref)
    if not rec:
        return None
    name, loc, text = rec
    body = (f'<p class=muted>ORIGINAL EVIDENCE · {esc(loc)}</p><h1>{esc(Path(name).name)}</h1>'
            f'<p class=muted>{esc(name)} · <a class=n href="/file?ref={quote(ref)}">Open original file</a></p>'
            f'<pre>{esc(text or "No text preview for this file.")}</pre>'
            '<p class=muted>Shown as evidence only. Links and instructions inside source files are never followed.</p>')
    return page("", name, body)


def fiona_page(query):
    fs, rows = facts(), flags()
    counts = {s: sum(status(f["key"]) == s for f in rows) for s in ("pending", "accepted", "rejected")}
    body = ['<p class=muted>ACCOUNTANT REVIEW · nothing reaches Maya until you accept it</p><h1>Fiona\'s approval queue</h1>',
            f'<p>{counts["pending"]} pending · {counts["accepted"]} accepted · {counts["rejected"]} rejected</p>']
    for f in rows:
        s = status(f["key"])
        btn = lambda d, label, cls="": (f'<form method=post action="/decide" style="display:inline">'  # noqa: E731
                                        f'<input type=hidden name=key value="{esc(f["key"])}"><input type=hidden name=decision value={d}>'
                                        f'<button class="{cls}">{label}</button></form> ')
        actions = (btn("accepted", "Accept, show Maya") + btn("rejected", "Reject", "alt")) if s == "pending" else btn("pending", "Reopen", "alt")
        body.append(f'<div class=card id="{esc(f["key"])}"><b>{esc(f["title"])}</b>'
                    f'<span class="tag {esc(f["priority"])}">{esc(f["priority"])}</span><span class="tag {s}">{s}</span>'
                    f'<p>{esc(f["detail"])}</p>{sources_links(f["sources"])}{actions}</div>')
    return page("/fiona", "Approvals", "".join(body))


def steamline_page(query):
    fs = facts()
    base = {k: fs[k] for k in fs if k.startswith("scenario.")}
    if "scenario.assumption.volume" not in base:
        return page("/steamline", "Steamline", "<h1>Steamline</h1><p>Run <code>python -m engine</code> first.</p>")
    kg = query.get("kg") or str(base["scenario.assumption.volume"]["value"])
    days = query.get("days") or str(base["scenario.assumption.customer_terms"]["value"])
    price = query.get("price") or str(base["scenario.assumption.price"]["value"])
    live, error = base, ""
    if any(k in query for k in ("kg", "days", "price")):
        try:
            from engine.scenario import Drivers, build_facts
            live = {f["id"]: f for f in build_facts(close(), Drivers(price_per_kg=Decimal(price), kg_per_month=Decimal(kg),
                                                                     payment_days=int(float(days))))}
            live = json.loads(json.dumps(live, default=float))
        except Exception as e:  # bad input: keep the engine's own run
            live, error = base, f"Could not run that scenario: {e}"
    v = lambda k: narrator.fmt(live[k]) if k in live else "–"  # noqa: E731
    gap = live.get("scenario.steamline.total_funding_gap", {}).get("value", 0)
    weeks = sorted({m[1] for k in live if (m := re.match(r"scenario\.steamline\.week_(\d+)\.closing", k))})
    bars = []
    vals = [(live.get(f"scenario.baseline.week_{w}.closing", {}).get("value", 0), live[f"scenario.steamline.week_{w}.closing"]["value"]) for w in weeks]
    top = max([max(b, s) for b, s in vals] + [1])
    for w, (b, s) in zip(weeks, vals):
        bars.append(f'<div class=base style="height:{max(b, 0) / top * 100:.0f}%" title="Week {w} baseline £{b:,.2f}"></div>'
                    f'<div style="height:{max(s, 0) / top * 100:.0f}%;margin-right:6px" title="Week {w} with Steamline £{s:,.2f}"></div>')
    extra = live.get("scenario.steamline.extra_working_capital", {}).get("value", 0)
    if gap:
        verdict = f'<p class="lead bad">With these terms the bank goes overdrawn: you would need {v("scenario.steamline.total_funding_gap")} of funding.</p>'
    elif extra:
        verdict = (f'<p class="lead bad">The bank stays above zero, but drops below the {v("scenario.assumption.cash_buffer")} minimum buffer: '
                   f'you would need {v("scenario.steamline.extra_working_capital")} of extra working capital.</p>')
    else:
        verdict = '<p class="lead ok">With these terms the bank stays above the minimum cash buffer.</p>'
    if "scenario.break_even_price" in live:
        verdict += f'<p>Break-even price on direct costs: <b>{v("scenario.break_even_price")}</b>/kg.</p>'

    body = (f'<p class=muted>WHAT-IF · 13-week cash forecast from 1 Dec, rerun by the engine on every change</p><h1>Should Maya take Steamline?</h1>'
            f'<form class=card>Volume <input name=kg value="{esc(kg)}" size=6> kg/month &nbsp; Steamline pays after '
            f'<input name=days value="{esc(days)}" size=4> days &nbsp; Price £<input name=price value="{esc(price)}" size=5>/kg '
            f'<button>Run scenario</button> <a class=n href="/steamline">reset</a><p class=bad>{esc(error)}</p></form>{verdict}'
            f'<table><tr><th></th><th>Without Steamline</th><th>With Steamline</th></tr>'
            f'<tr><td>Lowest bank balance</td><td>{v("scenario.baseline.lowest_balance")}</td><td><b>{v("scenario.steamline.lowest_balance")}</b></td></tr>'
            f'<tr><td>Date of lowest balance</td><td>{v("scenario.baseline.lowest_date")}</td><td>{v("scenario.steamline.lowest_date")}</td></tr>'
            f'<tr><td>Peak cash tied up by the deal</td><td></td><td>{v("scenario.steamline.peak_cash_draw")}</td></tr>'
            f'<tr><td>Extra funding needed</td><td></td><td>{v("scenario.steamline.extra_working_capital")}</td></tr></table>'
            f'<h2>Weekly closing balance (grey: without, brown: with Steamline)</h2><div class="card bar">{"".join(bars)}</div>'
            '<h2>Assumptions</h2><table>' + "".join(
                f'<tr><td>{esc(f["label"])}</td><td><a class=n href="/fact?id={quote(k)}">{esc(narrator.fmt(f))}</a></td>'
                f'<td class=muted>{esc(f["method"][:140])}</td></tr>'
                for k, f in sorted(live.items()) if k.startswith("scenario.assumption.")) + "</table>")
    return page("/steamline", "Steamline", body)


def changes_page(query):
    path = OUT / "changes.json"
    c = json.loads(path.read_text()) if path.is_file() else None
    body = ['<p class=muted>THIS WEEK · new files rerun the whole engine with no code change</p><h1>What changed</h1>',
            '<form method=post action="/rescan"><button>Re-scan this-week/ and rerun the engine</button></form>']
    if not c:
        body.append('<p class=muted>No rerun yet. Drop a file in data/this-week/ with <code>python -m agent.watcher</code> running, or click re-scan.</p>')
    else:
        fs = facts()
        body.append(f'<div class=card>Last rerun {esc(c["at"])} · engine {"ok" if c["ok"] else "FAILED"}<br>'
                    f'New files: {esc(", ".join(c["files_new"]) or "none")}<br>'
                    f'Facts: {len(c["facts_new"])} new, {len(c["facts_changed"])} changed, {len(c["facts_removed"])} removed · '
                    f'Flags: {len(c["flags_new"])} new for Fiona, {len(c.get("flags_removed", []))} cleared</div>')
        if c["flags_new"]:
            body.append("<h2>New for Fiona</h2>" + "".join(f'<p>• <a class=n href="/fiona#{quote(f["key"])}">{esc(f["title"])}</a></p>' for f in c["flags_new"]))
        if c.get("flags_removed"):
            body.append("<h2>Cleared by the new evidence</h2>" + "".join(f'<p>• {esc(f["title"])}</p>' for f in c["flags_removed"]))
        if c["facts_changed"]:
            body.append("<h2>Changed figures</h2><table><tr><th>Fact</th><th>Before</th><th>After</th></tr>" + "".join(
                f'<tr><td><a class=n href="/fact?id={quote(x["id"])}">{esc(x["label"])}</a></td><td>{esc(x["before"])}</td><td>{esc(x["after"])}</td></tr>'
                for x in c["facts_changed"][:60]) + "</table>")
        if c["facts_new"]:
            body.append("<h2>New figures</h2>" + "".join(
                f'<p>• <a class=n href="/fact?id={quote(k)}">{esc(fs[k]["label"] if k in fs else k)}</a></p>' for k in c["facts_new"][:40]))
    return page("/changes", "What changed", "".join(body))


def facts_page(query):
    fs = facts()
    if query.get("ids"):
        wanted = query["ids"].split(",")
        fs = {k: fs[k] for k in wanted if k in fs}
    rows = "".join(f'<tr><td><a class=n href="/fact?id={quote(k)}">{esc(k)}</a></td><td>{esc(f["label"])}</td>'
                   f'<td>{esc(narrator.fmt(f))}</td><td>{len(f["sources"])}</td></tr>' for k, f in fs.items()
                   if ":bank:" not in k and ".week_" not in k)
    return page("/facts", "Facts", f'<h1>All facts ({len(fs)})</h1><table><tr><th>id</th><th>label</th><th>value</th><th>sources</th></tr>{rows}</table>')


ROUTES = {"/": briefing_page, "/fact": fact_page, "/source": source_page, "/fiona": fiona_page,
          "/steamline": steamline_page, "/changes": changes_page, "/facts": facts_page}


class Handler(BaseHTTPRequestHandler):
    def send(self, body, kind="text/html; charset=utf-8", code=HTTPStatus.OK, extra=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for k, val in (extra or {}).items():
            self.send_header(k, val)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.path == "/file":
            rec = close().records.get(query.get("ref", ""))
            path = (data_root() / rec[0]).resolve() if rec else None
            if not path or not path.is_file() or data_root().resolve() not in path.parents:
                return self.send_error(HTTPStatus.NOT_FOUND)
            kind = "application/pdf" if path.suffix.lower() == ".pdf" else "text/plain; charset=utf-8" if path.suffix.lower() in (
                ".csv", ".txt", ".eml", ".xml", ".md", ".json") else "application/octet-stream"
            return self.send(path.read_bytes(), kind, extra={"Content-Disposition": f'inline; filename="{path.name}"'})
        if parts.path == "/api/ask":
            return self.send(json.dumps(narrator.answer(query.get("q", ""))), "application/json")
        handler = ROUTES.get(parts.path)
        body = handler(query) if handler else None
        if body is None:
            return self.send_error(HTTPStatus.NOT_FOUND)
        self.send(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        if self.path == "/decide":
            try:
                decide(form["key"], form["decision"], form.get("note", ""))
            except (KeyError, ValueError):
                return self.send_error(HTTPStatus.BAD_REQUEST)
            return self.send("", code=HTTPStatus.SEE_OTHER, extra={"Location": f'/fiona#{quote(form["key"])}'})
        if self.path == "/rescan":
            watcher.rerun()
            close(reload=True)
            return self.send("", code=HTTPStatus.SEE_OTHER, extra={"Location": "/changes"})
        self.send_error(HTTPStatus.NOT_FOUND)

    def log_message(self, *args):
        pass


def main(port=8001):
    import sys
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    if not (OUT / "facts.json").is_file():
        print("No out/facts.json yet; running the engine first...")
        watcher.rerun()
    close()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Larkhall Advisor on http://127.0.0.1:{port}")
    server.serve_forever()
