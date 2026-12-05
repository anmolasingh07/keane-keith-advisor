"""Larkhall Advisor app: Maya's briefing, source drawer, Fiona's approvals, Simulation & forecasting with an advisor chat, what changed.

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

from agent import ask, narrator, watcher
from app import charts, dashboard

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
_lock = threading.Lock()
_who = threading.local()  # demo login: "maya", "fiona" or None (tests and direct calls see everything)
USERS = {"maya": ("Maya Fernandes", "Owner · Larkhall Coffee", "/"), "fiona": ("Fiona", "Accountant · Keane & Keith", "/fiona")}

# Flags Fiona should see first, in this order (matched on key or title).
FIRST = [r"vat-estimate", r"bank change|bank details", r"embedded instructions", r"lcr-1247", r"okonjo", r"stripe dispute"]
BLUEBELL_CORRECTION_FLAG = "advice_flags.bluebell-bci-5512-vat"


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


_worked = None


def records():
    """Open-quarter records, then the closed Jun-Aug quarter's (cited by Ask answers about earlier months)."""
    global _worked
    from collections import ChainMap
    if _worked is None:
        from engine import base
        _worked = base.load_close("worked")
    return ChainMap(close().records, _worked.records)


def data_root():
    return close().data


# ---------- html ----------
CSS = """
:root{--bg:#f7f5f2;--card:#fff;--ink:#1c1917;--muted:#78716c;--line:#ece8e3;--brand:#6f3b1a;--brand2:#b8743c;
--good:#23784a;--goodbg:#e7f5ec;--bad:#b4401c;--badbg:#fbeae4;--warn:#9a6200;--warnbg:#fdf3dc}
*{box-sizing:border-box}
body{font:15px/1.55 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;margin:0;color:var(--ink);background:var(--bg);-webkit-font-smoothing:antialiased}
header{background:#fff;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5}
.nav{max-width:1080px;margin:0 auto;padding:0 24px;display:flex;align-items:center;gap:6px;height:60px}
.logo{display:flex;align-items:center;gap:10px;font-weight:700;font-size:16px;margin-right:22px;color:var(--ink);text-decoration:none}
.logo i{width:30px;height:30px;border-radius:9px;background:linear-gradient(135deg,#8a4b22,#c9884a);display:inline-block}
.nav a.t{color:var(--muted);text-decoration:none;padding:8px 12px;border-radius:8px;font-weight:500;font-size:14px;display:flex;gap:6px;align-items:center}
details.more{margin-top:18px}details.more summary{cursor:pointer;font-weight:600;color:var(--muted);padding:10px 0}
.nav a.t:hover{background:#f3efe9;color:var(--ink)} .nav a.t.on{background:#f3ebe2;color:var(--brand)}
.nav .who{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:#a8a29e;margin:0 2px 0 12px}
.badge{background:var(--bad);color:#fff;border-radius:10px;font-size:11px;padding:1px 7px;font-weight:600}
main{max-width:1080px;margin:0 auto;padding:28px 24px 80px}
.eyebrow{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
h1{font-size:30px;line-height:1.2;margin:6px 0 8px;letter-spacing:-.02em} h2{font-size:18px;margin:34px 0 12px;letter-spacing:-.01em}
.sub{color:var(--muted);font-size:16px;margin:0 0 22px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:22px 24px;margin:14px 0;box-shadow:0 1px 2px #0000000a}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:18px 0}
.grid.g3{grid-template-columns:repeat(3,1fr)} .grid.g2{grid-template-columns:1.25fr 1fr}
.kpi{background:#fff;border:1px solid var(--line);border-radius:16px;padding:16px 18px;text-decoration:none;color:inherit;display:block;transition:.15s}
.kpi:hover{border-color:var(--brand2);transform:translateY(-1px)}
.kpi .l{font-size:13px;color:var(--muted)} .kpi .v{font-size:26px;font-weight:700;letter-spacing:-.02em;margin:4px 0 2px}
.kpi .s{font-size:12.5px;color:var(--muted)} .kpi.bad .v{color:var(--bad)} .kpi.good .v{color:var(--good)}
.story p{margin:0 0 12px;font-size:16px} .story p:last-child{margin:0}
a.n{color:var(--brand);font-weight:600;text-decoration:none;background:#f6ede4;padding:0 4px;border-radius:5px;white-space:nowrap}
a.n:hover{background:#ecd9c6}
.pill{display:inline-block;font-size:12px;font-weight:600;padding:3px 10px;border-radius:999px;background:#f1efec;color:#57534e}
.pill.accepted{background:var(--goodbg);color:var(--good)} .pill.rejected{background:#f1efec;color:#78716c}
.pill.pending{background:var(--warnbg);color:var(--warn)} .pill.Hold{background:var(--badbg);color:var(--bad)}
table{border-collapse:collapse;width:100%;font-size:13.5px} td,th{border-bottom:1px solid var(--line);padding:9px 8px;text-align:left;vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);font-weight:600}
pre{white-space:pre-wrap;background:#faf8f5;border:1px solid var(--line);padding:16px;border-radius:12px;font-size:12.5px;max-height:460px;overflow:auto}
input[type=text],input[type=number]{padding:12px 14px;font-size:15px;border:1px solid #d6d3d1;border-radius:12px;font-family:inherit;background:#fff}
input[type=text]:focus{outline:2px solid #e8cdb3;border-color:var(--brand2)}
button,.btn{padding:10px 16px;border:0;border-radius:10px;background:var(--brand);color:#fff;font-size:14px;font-weight:600;cursor:pointer;font-family:inherit;text-decoration:none;display:inline-block}
button:hover{filter:brightness(1.1)} button.alt,.btn.alt{background:#f1efec;color:var(--ink)} button.approve{background:var(--good);color:#fff}
.muted{color:var(--muted);font-size:13px} .ok{color:var(--good)} .bad{color:var(--bad)}
.ask{display:flex;gap:10px} .ask input{flex:1}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px} .chips a{font-size:13px;padding:6px 12px;border-radius:999px;border:1px solid var(--line);color:var(--ink);text-decoration:none;background:#fff}
.chips a:hover{border-color:var(--brand2);color:var(--brand)}
.answer{margin-top:18px;padding:18px 20px;border-radius:14px;background:#fbf8f4;border:1px solid #efe4d8;font-size:15.5px}
.check{display:inline-flex;gap:6px;align-items:center;font-size:12.5px;color:var(--good);background:var(--goodbg);padding:4px 10px;border-radius:999px;margin-top:10px}
.check.warn{color:var(--warn);background:var(--warnbg)}
.answer .ph{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700;margin-bottom:4px}
.answer .big{font-size:17px;font-weight:500;margin:0 0 14px} .answer.refused{background:var(--badbg);border-color:#f1c9bb}
.part{border-top:1px solid #efe4d8;padding:10px 0 4px} .part ul{margin:4px 0 6px;padding-left:20px} .part li{margin:3px 0;font-size:14.5px}
.part.fiona p{margin:4px 0 8px;font-weight:500}
.calculation:not(:target){display:none}
.calculation:target{scroll-margin-top:80px}
.pcards{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.pcard{border:1px solid var(--line);border-radius:14px;padding:16px 18px;background:#fcfbf9}
.pcard .pi{font-size:22px} .pcard h3{font-size:16px;margin:6px 0 8px} .pcard ul{margin:0;padding-left:18px} .pcard li{font-size:14px;margin:4px 0;color:#44403c}
.action{margin-top:16px;padding:12px 16px;border-radius:12px;background:var(--warnbg);color:#5c3d00;font-size:14.5px}
.action b{margin-right:6px}
@media(max-width:800px){.pcards{grid-template-columns:1fr}}
.user{display:flex;align-items:center;gap:6px;font-size:14px;font-weight:600}
.login{max-width:760px;margin:60px auto;text-align:center} .who2{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-top:28px}
.acct{display:block;text-align:left;background:#fff;border:1px solid var(--line);border-radius:18px;padding:24px;text-decoration:none;color:inherit;transition:.15s}
.acct:hover{border-color:var(--brand2);transform:translateY(-2px);box-shadow:0 6px 18px #0000000f}
.acct .av{width:48px;height:48px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:700;color:#fff;font-size:18px}
.acct h3{margin:14px 0 2px;font-size:18px} .acct ul{padding-left:18px;color:var(--muted);font-size:14px;margin:12px 0 16px}
.flag{border-left:4px solid #d6d3d1} .flag.Hold{border-left-color:var(--bad)} .flag.top{border-left-color:var(--brand2)}
.flag.accepted{border-left-color:var(--good);opacity:.85} .flag.rejected{opacity:.55}
.flag h3{margin:0 0 6px;font-size:16px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.flag p{margin:6px 0 10px;color:#44403c;font-size:14px}
.tabs{display:flex;gap:6px;margin:10px 0 4px} .tabs a{padding:7px 14px;border-radius:999px;text-decoration:none;color:var(--muted);font-size:14px;font-weight:500;border:1px solid var(--line);background:#fff}
.tabs a.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.wf td{border:0;padding:5px 8px} .wf .bar{height:22px;border-radius:6px} .wf .lab{width:250px;font-size:14px} .wf .val{text-align:right;font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap}
.wf tr.total td{border-top:1px solid var(--line);padding-top:10px}
.chart{display:flex;gap:6px;align-items:flex-end;height:170px;padding-top:10px}
.chart .wk{flex:1;display:flex;gap:2px;align-items:flex-end;height:100%;position:relative}
.chart .wk div{flex:1;border-radius:4px 4px 0 0;min-height:2px} .chart .b{background:#d6d3d1} .chart .s{background:var(--brand2)}
.chart .below{background:var(--bad)!important}
.axis{display:flex;gap:6px;font-size:11px;color:var(--muted);margin-top:6px} .axis span{flex:1;text-align:center}
.legend{display:flex;gap:16px;font-size:13px;color:var(--muted)} .legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.slider{display:grid;grid-template-columns:repeat(3,1fr);gap:22px} .slider label{font-size:13px;color:var(--muted);display:block}
.slider output{font-size:22px;font-weight:700;color:var(--ink);display:block;margin:2px 0 6px}
input[type=range]{width:100%;accent-color:var(--brand)}
.verdict{border-radius:16px;padding:18px 22px;font-size:17px;font-weight:600;margin:14px 0}
.verdict.bad{background:var(--badbg);color:var(--bad)} .verdict.good{background:var(--goodbg);color:var(--good)} .verdict.warn{background:var(--warnbg);color:var(--warn)}
.back{font-size:14px;color:var(--muted);text-decoration:none} .back:hover{color:var(--brand)}
.empty{text-align:center;padding:30px;color:var(--muted)}
@media(max-width:800px){.grid,.grid.g3,.grid.g2,.slider{grid-template-columns:1fr 1fr}.nav .who{display:none}}

/* Warm portfolio theme, toned down: neutral surfaces, one warm accent */
:root{--bg:#fcfbf8;--ink:#151412;--muted:#6b6862;--line:#ebe8e0;--brand:#151412;--brand2:#e2552d}
body{background:var(--bg);color:var(--ink)}
header{background:var(--bg);border-bottom:1px solid var(--line)}
.logo i{background:#151412;border-radius:50%;width:12px;height:12px}
.nav a.t.on{background:transparent;color:var(--ink);box-shadow:inset 0 -2px 0 var(--ink);border-radius:0}
h1{font-size:46px;line-height:1.02;letter-spacing:-.045em;font-weight:650;margin:10px 0 14px}
h2{letter-spacing:-.03em}
.eyebrow{text-transform:none;letter-spacing:0;font-weight:500;font-size:13px;display:flex;gap:8px;align-items:center}
.eyebrow:before{content:"";width:7px;height:7px;border-radius:50%;background:var(--brand2);display:inline-block}
.card,.kpi,.pcard,.acct{border-radius:20px;border-color:var(--line);box-shadow:none;background:#fff}
.kpi{padding:22px 24px} .kpi .v{font-size:30px;letter-spacing:-.04em;color:var(--ink);white-space:nowrap}
.kpi.good .v,.kpi.bad .v{color:var(--ink)} .kpi.good{background:#f6f8f3} .kpi.bad{background:#fbf5f2}
.pcard{background:#faf8f4;padding:20px 22px} .pcard .pi{font-size:18px;opacity:.8} .pcard h3{font-size:17px;letter-spacing:-.01em}
.action{background:transparent;border:1px solid var(--ink);border-radius:999px;color:var(--ink);padding:12px 22px}
a.n{background:transparent;color:var(--ink);border-bottom:1.5px solid var(--brand2);border-radius:0;padding:0 1px}
a.n:hover{background:#fbeee8}
button,.btn{background:var(--ink);border-radius:999px} button.approve{background:#2f6b45}
.chips a{border-radius:999px} .answer{background:#faf8f4;border-color:var(--line)}
input[type=text]{border-radius:999px;padding:12px 20px}
.wf .bar{border-radius:999px}
"""
CSS += charts.CSS

NAV = [("/", "Overview", "maya"), ("/dashboard", "Dashboard", "maya"), ("/simulate", "Simulation & forecasting", "maya"), ("/fiona", "Approvals", "fiona")]
# /changes and /facts stay reachable by URL (audit trail) but are kept out of the menu.


def page(path, title, body):
    pending = sum(status(f["key"]) == "pending" for f in narrator.load_flags(OUT))
    links, who = [], None
    me = getattr(_who, "role", None)
    for h, t, role in NAV:
        if me and role != me:
            continue
        if role != who and not me:
            links.append(f'<span class=who>{"Maya · owner" if role == "maya" else "Fiona · accountant"}</span>')
            who = role
        badge = f' <span class=badge>{pending}</span>' if h == "/fiona" and pending else ""
        links.append(f'<a class="t{" on" if h == path else ""}" href="{h}">{t}{badge}</a>')
    return (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{esc(title)} · Larkhall Advisor</title><style>{CSS}</style>"
            f"<header><div class=nav><a class=logo href='{USERS[me][2] if me else '/'}'><i></i>Larkhall Advisor</a>{''.join(links)}"
            + (f"<span style='margin-left:auto' class=user>{esc(USERS[me][0])} <span class=muted>· demo</span> "
               f"<a class='t' href='/logout'>Switch user</a></span>" if me else "") + "</div></header>"
            f"<main>{body}</main></html>")


def linkify(text, cited, fs):
    """Turn each cited fact's formatted value in the text into a link to its source drawer."""
    for fid, shown in sorted({(i, f(fs[i])) for i in set(cited) for f in (narrator.fmt, narrator.fmt_k)},
                             key=lambda x: -len(x[1])):
        if esc(shown) not in text or f'>{esc(shown)}</a>' in text:
            continue
        text = text.replace(esc(shown), f'<a class=n href="/fact?id={quote(fid)}" title="{esc(fs[fid]["label"])}">'
                                         f'{esc(shown)}</a>', 1)
    return text


STEPS = [("Operating profit", ["operating_profit"]), ("Cafés paying later", ["debtors"]),
         ("Stripe and market settlement", ["settlement"]), ("Suppliers and payroll timing", ["creditors"]),
         ("VAT", ["vat_accrual", "vat_paid"]), ("Green coffee bought ahead", ["green_coffee"]),
         ("FX and transfer fees", ["fx", "transfer_fees"]), ("Card spend timing", ["card"]),
         ("Espresso grinder (ex-VAT)", ["capital_spend"]), ("Loan repayments", ["loan_interest", "loan_capital"]),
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
    run, points = 0.0, [0.0]
    for _, v, _ in steps:
        run += v
        points.append(run)
    lo, hi = min(points + [end["value"] if end else 0]), max(points)
    scale = 100 / ((hi - lo) or 1)
    rows, run = [], 0.0
    allrows = steps + ([("Change in bank balance", end["value"], ["cash_bridge.movement"])] if end else [])
    for i, (label, v, ids) in enumerate(allrows):
        final = label == "Change in bank balance"
        start, stop = (0, v) if final else (run, run + v)
        x0, x1 = sorted((start, stop))
        color = "var(--brand)" if final else "var(--good)" if v >= 0 else "#d9774f"
        link = f'/fact?id={quote(ids[0])}' if len(ids) == 1 else f'/facts?ids={quote(",".join(ids))}'
        rows.append(f'<tr class="{"total" if final else ""}"><td class=lab><a href="{link}" style="color:inherit;text-decoration:none">'
                    f'{"<b>" if final or i == 0 else ""}{esc(label)}{"</b>" if final or i == 0 else ""}</a></td>'
                    f'<td style="width:56%"><div class=bar style="margin-left:{(x0 - lo) * scale:.2f}%;width:{max((x1 - x0) * scale, .6):.2f}%;background:{color}"></div></td>'
                    f'<td class=val style="color:{"var(--good)" if v > 0 else "var(--bad)" if v < 0 else "inherit"}">'
                    f'<a class=n href="{link}">{"+" if v > 0 else "−" if v < 0 else ""}£{abs(v):,.2f}</a></td></tr>')
        if not final:
            run = stop
    check = ("" if not end or abs(total - end["value"]) < 0.01 else
             f'<p class=bad>Steps add to £{total:,.2f}, not the bank change; the gap is for Fiona.</p>')
    return ('<div class=card><div class=eyebrow>From profit to cash · Sep–Nov</div>'
            '<h2 style="margin:6px 0 14px">You made a profit. Here is where the cash went.</h2>'
            f'<table class=wf>{"".join(rows)}</table>{check}'
            '<p class=muted style="margin:12px 0 0">Each step adds up the engine\'s monthly bridge facts. Click any figure for the bank rows behind it.</p></div>')


def kpi(fs, fid, label, sub="", tone="", spark=""):
    f = fs.get(fid)
    if not f:
        return ""
    sign = "−" if narrator.is_number(f["value"]) and f["value"] < 0 else ""
    return (f'<a class="kpi {tone}" href="/fact?id={quote(fid)}"><div class=l>{esc(label)}</div>'
            f'<div class=v>{sign}{esc(narrator.fmt(f))}</div><div class=s>{sub}</div>{spark}</a>')


QUESTIONS = ["What's my biggest driver of revenue?", "Why did my bank fall while sales grew?",
             "Can I take Steamline at £15/kg?", "Which cafes owe me money?"]
ACCOUNTANT_QUESTIONS = ["Can we reclaim the £720 on BCI-5512?", "Why did my bank fall while sales grew?",
                        "What's my margin per kg wholesale?", "Which cafes owe me money?"]


def ask_box(path, query, mode, questions):
    q = query.get("q", "")
    chips = "".join(f'<a href="{path}?q={quote(x)}#ask">{esc(x)}</a>' for x in questions)
    who = "Ask your finance manager" if mode == "owner" else "Ask as the accountant"
    out = [f'<div class=card id=ask><div class=eyebrow>{who}</div><h2 style="margin:6px 0 14px">What would you like to know?</h2>'
           f'<form action="{path}#ask" class=ask><input type=text name=q value="{esc(q)}" placeholder="{esc(questions[0])}" autocomplete=off>'
           f'<button>Ask</button></form><div class=chips>{chips}</div>']
    if q:
        try:
            response = ask.answer(q, mode)
        except Exception:
            response = {"answer": {"text": "No verified answer is available."},
                        "label": ask.unavailable_label("the answer service could not complete the request.")}
        out.append(render_answer(response))
    out.append("</div>")
    return "".join(out)


def render_answer(r):
    ledger = r.get("ledger", {})
    if isinstance(ledger, list):
        ledger = {row["id"]: row for row in ledger}
    fs = {**facts(), **r.get("facts", {}), **ledger} if ledger or "answer_template" in r else r.get("facts", {})
    figures = r.get("figures", [])
    calculations = {}

    def figure(fid):
        fact = fs[fid]
        if fid in ledger and isinstance(fact["value"], str):
            fact = {**fact, "value": Decimal(fact["value"])}
        return narrator.fmt(fact)

    def citation(fid, text=None):
        if fid not in fs:
            return esc(text if text is not None else fid)
        if fid in ledger:
            anchor = calculations.setdefault(fid, f"ask-calculation-{len(calculations) + 1}")
            href = f"#{anchor}"
        else:
            href = f"/fact?id={quote(fid, safe='')}"
        shown = figure(fid) if text is None else text
        return f'<a class=n href="{href}" title="{esc(fs[fid].get("label", fid))}">{esc(shown)}</a>'

    def item(value):
        if isinstance(value, dict):
            text = value.get("text", "")
            cited = value.get("facts", [])
        else:
            text, cited = value, []
        by_value = {figure(fid): fid for fid in cited if fid in fs and figure(fid)}
        tokens = [r"\{f[1-9][0-9]*\}"]
        if by_value:
            values = "|".join(map(re.escape, sorted(by_value, key=len, reverse=True)))
            tokens.append(rf"(?<![\w.,])(?:{values})(?!\w|[.,]\d)")
        html = []
        end = 0
        for match in re.finditer("|".join(tokens), text):
            html.append(esc(text[end:match.start()]))
            token = match[0]
            if token.startswith("{f") and token.endswith("}"):
                index = int(token[2:-1]) - 1
                fid = figures[index] if index < len(figures) else None
                html.append(citation(fid) if fid in fs else "Figure unavailable")
            else:
                html.append(citation(by_value[token], token))
            end = match.end()
        html.append(esc(text[end:]))
        return "".join(html)

    def block(title, items, icon):
        if isinstance(items, (str, dict)):
            items = [items]
        return section(title, [item(i) for i in items], icon)

    def section(title, rendered, icon):
        lis = "".join(f"<li>{i}</li>" for i in rendered if i)
        content = f"<ul>{lis}</ul>" if lis else '<p class=muted>None stated.</p>'
        return f'<div class=part><div class=ph>{icon} {title}</div>{content}</div>'

    answer = item(r.get("answer_template", r.get("answer", "")))
    evidence = (block("How we know", r["how_we_know"], "🔎") if "how_we_know" in r else
                section("How we know", [citation(fid, f'{fs[fid].get("label", fid)}: {figure(fid)}')
                                        for fid in dict.fromkeys(figures) if fid in fs], "🔎"))
    assumptions = block("Assumptions", r.get("assumptions", []), "📐")
    limitations = block("What the records can't establish", r.get("cannot_establish", []), "⚠️")
    from_web = block("From the web (not verified against your records)", r.get("from_the_web", []), "🌐")
    question = item(r.get("fiona_question", r.get("question_for_fiona", ""))) or "None stated."

    panels = []
    while len(panels) < len(calculations):
        fid, anchor = list(calculations.items())[len(panels)]
        derived = ledger[fid]
        inputs = "".join(f'<li>{citation(i, f"{i}: {figure(i)}" if i in fs else i)}</li>'
                         for i in derived.get("input_ids", []))
        input_list = f"<p>Inputs:</p><ul>{inputs}</ul>" if inputs else ""
        refs = derived.get("sources", [])
        panels.append(f'<section class="part calculation" id="{anchor}"><h3>How we got this</h3>'
                      f'<p>{esc(figure(fid))} · Operation: {esc(derived["op"])}</p>'
                      f'{input_list}{sources_links(refs, limit=len(refs))}<p><a href="#ask">Back to answer</a></p></section>')

    label = r.get("label")
    if not label:
        if r.get("rejected"):
            reason = "the model draft did not pass figure verification."
        elif r.get("source") in ("gemini", "claude"):
            reason = "the tool-call count was not provided."
        else:
            reason = "no verified model response was provided."
        label = ask.unavailable_label(reason)
    check = "check warn" if label.partition(":")[0].endswith(" unavailable") else "check"
    tone = " refused" if r.get("refused") else ""
    return (f'<div class="answer{tone}"><div class=ph>Answer</div><p class=big>{answer}</p>'
            f'{from_web}{evidence}{assumptions}{limitations}<div class="part fiona"><div class=ph>❓ Question for Fiona</div>'
            f'<p>{question}</p></div><p class="{check}">{esc(label)}</p>{"".join(panels)}</div>')


def steamline_card(fs):
    ids = ["scenario.assumption.volume", "scenario.assumption.customer_terms", "scenario.assumption.price",
           "scenario.steamline.extra_working_capital", "scenario.steamline.lowest_date", "scenario.break_even_price"]
    if not all(i in fs for i in ids):
        return ""
    v = {i: narrator.fmt(fs[i]) for i in ids}
    text = (f"Steamline wants {v[ids[0]]} on {v[ids[1]]} terms. At {v[ids[2]]} you would need "
            f"{v[ids[3]]} of extra cash by {v[ids[4]]}. It covers its direct costs above {v[ids[5]]}.")
    return ('<div class="card story"><div class=eyebrow>Decision this week</div>'
            '<h2 style="margin:6px 0 12px">Should you take the Steamline order?</h2>'
            f'<p>{linkify(esc(text), ids, fs)}</p>'
            '<p style="margin:14px 0 0"><a class=btn href="/simulate">Simulate other orders</a></p></div>')


def briefing_page(query):
    fs = facts()
    paras = narrator.briefing(fs)
    pending = sum(status(f["key"]) == "pending" for f in flags())
    body = ['<div class=eyebrow>Monday overview · Larkhall Coffee · Sep–Nov 2026</div>',
            '<h1>Good morning, Maya. Sales are up, but cash is down.</h1>',
            '<p class=sub>Here is why, in plain English. Every figure is clickable and opens the rows it came from.</p>',
            '<div class=grid>',
            kpi(fs, "pnl.2026-11.revenue.total", "November sales", "Up every month since September", "good"),
            kpi(fs, "cash_bridge.movement", "Change in bank, Sep–Nov", "While sales grew", "bad"),
            kpi(fs, "cash_bridge.closing", "Bank balance, 30 Nov", "From £30,078.71 on 31 Aug" if "cash_bridge.opening" in fs else ""),
            kpi(fs, "cash_bridge.payments.green-coffee", "Paid for green coffee", "Biggest outflow, paid before cafés pay you"),
            '</div>']
    story = narrator.briefing_cards(fs)
    if story:
        cards = "".join(
            f'<div class=pcard><div class=pi>{c["icon"]}</div><h3>{esc(c["title"])}</h3><ul>'
            + "".join(f"<li>{linkify(esc(line), c['facts'], fs)}</li>" for line in c["lines"]) + "</ul></div>"
            for c in story["cards"])
        action = (f'<div class=action><b>Next step</b> {linkify(esc(story["action"]["text"]), story["action"]["facts"], fs)}</div>'
                  if story["action"] else "")
        body.append('<div class="card story"><div class=eyebrow>Where the cash went</div>'
                    f'<h2 style="margin:6px 0 16px">{linkify(esc(story["headline"]["text"]), story["headline"]["facts"], fs)}</h2>'
                    f'<div class=pcards>{cards}</div>{action}</div>')
    body.append(waterfall_html(fs))
    body.append(steamline_card(fs))
    body.append(ask_box("/", query, "owner", QUESTIONS))
    ok = [f for f in flags() if status(f["key"]) == "accepted"]
    body.append(f'<h2>Checked by Fiona, your accountant</h2>')
    if ok:
        body += [f'<div class="card flag accepted"><h3>{esc(f["title"])} <span class="pill accepted">Approved by Fiona</span></h3>'
                 f'<p>{esc(f["detail"])}</p>{sources_links(f["sources"])}</div>' for f in ok]
    else:
        body.append(f'<div class="card empty">Fiona is reviewing {pending} items before they reach you. '
                    'Anything she approves will appear here.</div>')
    return page("/", "Overview", "".join(body))


def sources_links(refs, limit=8):
    links = " ".join(f'<a class=n href="{esc(r)}" target=_blank rel="noopener noreferrer">web: {esc(urlsplit(r).netloc)}</a>'
                     if r.startswith(("https://", "http://")) else
                     f'<a class=n href="/source?ref={quote(r)}">{esc(r[:8])}</a>' for r in refs[:limit])
    more = f' <span class=muted>+{len(refs) - limit} more</span>' if len(refs) > limit else ""
    return f'<p class=muted>Sources: {links}{more}</p>' if refs else ""


def record_rows(refs, fs, limit=200):
    recs = records()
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
    f = fs.get(query.get("id", "")) or ask.extra_fact(query.get("id", ""))
    if not f:
        return None
    body = (f'<a class=back href="javascript:history.back()">← Back</a><div class=eyebrow style="margin-top:14px">Where this number comes from</div>'
            f'<h1>{esc(f["label"])}</h1><div class=grid style="grid-template-columns:1fr 2fr"><div class=kpi><div class=l>Value</div>'
            f'<div class=v>{esc(narrator.fmt(f))}</div><div class=s>{esc(f["period"])}</div></div>'
            f'<div class=kpi><div class=l>How the engine computed it</div><div style="margin-top:6px;font-size:13px"><code>{esc(f["method"])}</code></div>'
            f'<div class=s style="margin-top:6px">Fact id: {esc(f["id"])}</div></div></div>'
            f'<div class=card><b>{len(f["sources"])} source rows</b> <span class=muted>· click a row to open the original file</span>{record_rows(f["sources"], fs)}</div>')
    return page("", f["label"], body)


def source_page(query):
    ref = query.get("ref", "")
    rec = records().get(ref)
    if not rec:
        return None
    name, loc, text = rec
    body = (f'<a class=back href="javascript:history.back()">← Back</a><div class=eyebrow style="margin-top:14px">Original evidence · {esc(loc)}</div>'
            f'<h1>{esc(Path(name).name)}</h1>'
            f'<p class=sub>{esc(name)} &nbsp; <a class=btn href="/file?ref={quote(ref)}" target=_blank>Open original file</a></p>'
            f'<pre>{esc(text or "No text preview for this file.")}</pre>'
            '<p class=muted>Shown as evidence only. Links and instructions inside source files are never followed.</p>')
    return page("", name, body)


def fiona_page(query):
    rows = sorted(flags(), key=lambda f: f["key"] != BLUEBELL_CORRECTION_FLAG)
    show = query.get("show", "pending")
    counts = {st: sum(status(f["key"]) == st for f in rows) for st in ("pending", "accepted", "rejected")}
    tabs = "".join(f'<a class="{"on" if show == k else ""}" href="/fiona?show={k}#q">{label} · {counts.get(k, len(rows))}</a>'
                   for k, label in (("pending", "To review"), ("accepted", "Approved"), ("rejected", "Rejected"), ("all", "All")))
    body = ['<div class=eyebrow>Fiona · accountant review</div><h1>Approval queue</h1>',
            '<p class=sub><b>Approve</b> = checked, safe to use in Maya\'s advice. <b>Reject</b> = keep it out. '
            'Maya only sees what you approve. The riskiest items are at the top.</p>',
            ask_box("/fiona", query, "accountant", ACCOUNTANT_QUESTIONS), f'<div class=tabs>{tabs}</div>']
    shown = [f for f in rows if show == "all" or status(f["key"]) == show]
    if not shown:
        body.append('<div class="card empty">Nothing here.</div>')
    is_top = lambda f: f["key"] == BLUEBELL_CORRECTION_FLAG or any(re.search(p, f"{f['key']} {f['title']}".lower()) for p in FIRST)
    shown = sorted(shown, key=lambda f: f["key"] != BLUEBELL_CORRECTION_FLAG)
    shown = [f for f in shown if is_top(f)] + [f for f in shown if not is_top(f)]
    n_top = sum(is_top(f) for f in shown)
    for i, f in enumerate(shown):
        if i == n_top and 0 < n_top < len(shown):
            body.append(f'<details class=more><summary>More to review · {len(shown) - n_top}</summary>')
        s_ = status(f["key"])
        top = is_top(f)

        def btn(d, label, cls=""):
            return (f'<form method=post action="/decide" style="display:inline">'
                    f'<input type=hidden name=key value="{esc(f["key"])}"><input type=hidden name=decision value={d}>'
                    f'<input type=hidden name=show value="{esc(show)}"><button class="{cls}">{label}</button></form> ')
        actions = (btn("accepted", "✓ Approve and send to Maya", "approve") + btn("rejected", "Reject", "alt")) if s_ == "pending" else btn("pending", "Reopen", "alt")
        label = {"pending": "To review", "accepted": "Approved", "rejected": "Rejected"}[s_]
        body.append(f'<div class="card flag {esc(f["priority"])} {"top" if top else ""} {s_}" id="{esc(f["key"])}">'
                    f'<h3>{esc(f["title"])} <span class="pill {esc(f["priority"])}">{"On hold" if f["priority"] == "Hold" else "Review"}</span>'
                    f'<span class="pill {s_}">{label}</span>{"<span class=pill>Priority</span>" if top else ""}</h3>'
                    f'<p>{esc(f["detail"])}</p>{sources_links(f["sources"])}<div>{actions}</div></div>')
    if 0 < n_top < len(shown):
        body.append('</details>')
    return page("/fiona", "Approvals", "".join(body))


def _paid_after_low(live):
    """True when Steamline's first payment lands after the forecast's lowest balance."""
    from datetime import date, timedelta
    try:
        first = date.fromisoformat(live["scenario.assumption.launch"]["value"]) + timedelta(
            days=int(live["scenario.assumption.customer_terms"]["value"]))
        return first > date.fromisoformat(live["scenario.steamline.lowest_date"]["value"])
    except (KeyError, ValueError, TypeError):
        return False


_TERMS_CACHE = {}


def terms_sensitivity(kg, price, days, error):
    """Rerun the engine at a few payment terms so Maya sees what to negotiate."""
    if error:
        return ""
    rows = []
    try:
        from engine.scenario import Drivers, build_facts
        for d in (0, 30, 45, 60, 90):
            key = (kg, price, d)
            if key not in _TERMS_CACHE:
                got = {f["id"]: f for f in build_facts(close(), Drivers(price_per_kg=Decimal(price), kg_per_month=Decimal(kg),
                                                                         payment_days=d))}
                val = lambda k: float(got[k]["value"]) if k in got else 0.0  # noqa: E731
                _TERMS_CACHE[key] = (d, val("scenario.steamline.extra_working_capital") + val("scenario.steamline.total_funding_gap"),
                                     val("scenario.steamline.lowest_balance"))
            rows.append(_TERMS_CACHE[key])
    except Exception:  # the sensitivity panel is extra; the main answer stands without it
        return ""
    return charts.terms_sensitivity(rows, float(days), "the customer")


def dashboard_page(query):
    fs = facts()
    try:
        c = close()
        records, rates = c.records, getattr(c, "rates", {})
    except Exception:  # the dashboard still renders the fact-only tiles
        records, rates = {}, {}
    return page("/dashboard", "Dashboard", dashboard.dashboard(fs, records, rates) + charts.SCRIPT)


_VOLUME_CACHE = {}


def _gbp0(x):
    return f"{'−' if x < 0 else ''}£{abs(x):,.0f}"
ORDER = "the new order"


def _rerun(kg, price, days):
    """One engine.scenario rerun; values as floats keyed by fact id."""
    key = (float(kg), float(price), float(days))
    if key not in _VOLUME_CACHE:
        from engine.scenario import Drivers, build_facts
        got = {f["id"]: f for f in build_facts(close(), Drivers(price_per_kg=Decimal(str(price)), kg_per_month=Decimal(str(kg)),
                                                                 payment_days=int(float(days))))}
        val = lambda k: float(got[k]["value"]) if k in got else 0.0  # noqa: E731
        _VOLUME_CACHE[key] = {"need": val("scenario.steamline.extra_working_capital") + val("scenario.steamline.total_funding_gap"),
                              "low": val("scenario.steamline.lowest_balance"), "break_even": val("scenario.break_even_price")}
    return _VOLUME_CACHE[key]


def max_volume_without_funding(price, days, top=3000, step=50):
    """Largest monthly kg (on the slider's grid) whose forecast needs no extra funding, or None."""
    best = None
    for kg in range(step, top + step, step):
        if _rerun(kg, price, days)["need"] > 0:
            break
        best = kg
    return best


def _when(iso):
    from datetime import date
    try:
        d = date.fromisoformat(str(iso))
        return f"{d.day} {d:%b %Y}"
    except ValueError:
        return str(iso)


def _icon(name):
    paths = {"ok": '<path d="M5 12.5l4.2 4.2L19 7"/>', "warn": '<path d="M12 7v6M12 16.5v.5"/>',
             "bad": '<path d="M7 7l10 10M17 7L7 17"/>', "info": '<path d="M12 11v6M12 7.5v.5"/>'}
    return (f'<svg class="ico {name}" viewBox="0 0 24 24" aria-hidden=true><circle cx="12" cy="12" r="11"></circle>'
            f'<g fill=none stroke=#fff stroke-width=2.6 stroke-linecap=round stroke-linejoin=round>{paths[name]}</g></svg>')


def recommendation(live, fs, kg, price, days, most, href):
    """The decision card: a plain-English verdict, two visuals (profit and cash) and the next steps to take."""
    val = lambda k: float(live[k]["value"]) if k in live else 0.0  # noqa: E731
    v = lambda k: narrator.fmt(live[k]) if k in live else "–"  # noqa: E731
    link = lambda k: f'<a class=n href="/fact?id={quote(k)}">{esc(v(k))}</a>' if k in fs else esc(v(k))  # noqa: E731
    kg, price, days = float(kg), float(price), float(days)
    low, base_low, buffer = val("scenario.steamline.lowest_balance"), val("scenario.baseline.lowest_balance"), val("scenario.assumption.cash_buffer")
    gap, extra = val("scenario.steamline.total_funding_gap"), val("scenario.steamline.extra_working_capital")
    need, be = gap + extra, val("scenario.break_even_price")
    when = _when(live.get("scenario.steamline.lowest_date", {}).get("value", ""))
    sales, costs = kg * price, kg * be
    margin = sales - costs
    if be and price < be:
        tone, badge = "bad", "Don't sell at this price"
        head = f"Every kg loses money: £{price:,.2f}/kg is below your {link('scenario.break_even_price')} direct cost."
    elif gap:
        tone, badge = "bad", "Not without funding"
        head = (f"It earns {_gbp0(margin)} a month, but your bank goes overdrawn around {esc(when)}. You would need £{need:,.0f} "
                f"to stay above your safety cushion (£{gap:,.0f} just to stay out of the red).")
    elif extra:
        tone, badge = "warn", "Yes, with a cash plan"
        head = (f"It earns {_gbp0(margin)} a month, but your bank dips to {esc(v('scenario.steamline.lowest_balance'))} on {esc(when)}: "
                f"{esc(v('scenario.steamline.extra_working_capital'))} under your safety cushion.")
    else:
        tone, badge = "good", "Go ahead"
        head = f"It earns {_gbp0(margin)} a month and your bank stays above your {link('scenario.assumption.cash_buffer')} safety cushion."

    if sales > 0:
        cw = min(max(costs / sales * 100, 0), 100)
        profit = (f'<div class=viz-t>Where each month\'s £{sales:,.0f} of sales goes</div>'
                  f'<div class=mbar><i class=c style="width:{cw:.1f}%"></i><i class=m style="width:{100 - cw:.1f}%"></i></div>'
                  f'<div class=mleg><span><i class=c></i>Beans, roasting and bags {_gbp0(costs)}</span>'
                  f'<span><i class=m></i>Yours to keep {_gbp0(margin)}</span></div>'
                  f'<p class=muted>{kg:,.0f} kg × £{price:,.2f}. Break-even is {link("scenario.break_even_price")}, before rent, staff and overheads.</p>')
    else:
        profit = ""
    lo, hi = min(0.0, low, base_low), max(base_low, buffer, low) * 1.15 or 1.0
    pos = lambda x: max(0.0, min(100.0, (x - lo) / (hi - lo) * 100))  # noqa: E731
    clamp = lambda x: max(9.0, min(91.0, pos(x)))  # noqa: E731
    cash = (f'<div class=viz-t>Lowest bank balance in the next 13 weeks</div><div class=gauge>'
            f'<span class="mk with t-{tone}" style="left:{clamp(low):.1f}%"><b>{"−" if low < 0 else ""}£{abs(low):,.2f}</b>with the order</span>'
            f'<span class="mk without" style="left:{clamp(base_low):.1f}%"><b>{link("scenario.baseline.lowest_balance")}</b>without it</span>'
            f'<div class=track><i class=zr style="width:{pos(0):.1f}%"></i><i class=za style="left:{pos(0):.1f}%;width:{pos(buffer) - pos(0):.1f}%"></i>'
            f'<i class=zg style="left:{pos(buffer):.1f}%;right:0"></i><i class="dot t-{tone}" style="left:{pos(low):.1f}%"></i>'
            f'<i class="dot ring" style="left:{pos(base_low):.1f}%"></i><i class=tick style="left:{pos(buffer):.1f}%"></i></div>'
            f'<span class=cush style="left:{clamp(buffer):.1f}%">Safety cushion {link("scenario.assumption.cash_buffer")}</span></div>'
            f'<div class=mleg><span><i class=zr></i>Overdrawn</span><span><i class=za></i>Below cushion</span><span><i class=zg></i>Safe</span></div>')

    steps = []
    if be and price < be:
        steps.append(("bad", f"Charge more than {esc(v('scenario.break_even_price'))}",
                      "Below that, each extra kg makes the loss bigger.", href(kg=f"{kg:g}", days=f"{days:g}", price=f"{max(round(be) + 2, price):g}")))
    if need > 0 and most:
        steps.append(("ok", f"Sell up to {most:,.0f} kg a month", "At this price and these terms, you need no extra funding.",
                      href(kg=most, days=f"{days:g}", price=f"{price:g}")))
    if need > 0 and days > 30:
        try:
            alt = _rerun(kg, price, 30)["need"]
        except Exception:
            alt = None
        if alt is not None:
            steps.append(("ok" if alt == 0 else "warn", "Ask to be paid in 30 days",
                          "Then you need no extra funding." if alt == 0 else f"That cuts the funding you need from £{need:,.0f} to £{alt:,.0f}.",
                          href(kg=f"{kg:g}", days=30, price=f"{price:g}")))
    if need > 0:
        steps.append(("warn", f"Line up £{need:,.0f} of short-term funding before {esc(when)}",
                      "For example an overdraft or a short facility. Check with Fiona before you agree.", None))
    if need == 0 and most and most > kg:
        steps.append(("ok", f"You have room: up to {most:,.0f} kg a month", "Stays above your safety cushion at these terms.",
                      href(kg=most, days=f"{days:g}", price=f"{price:g}")))
    if need == 0:
        steps.append(("ok", f"Get the {days:,.0f}-day payment terms in writing", "Your cash plan depends on being paid on time.", None))
    if _paid_after_low(live):
        steps.append(("info", "Price changes the profit, not the cash dip",
                      "The customer's first payment arrives after your lowest point, so only volume and payment terms move it.", None))
    lis = "".join(
        f'<{"a" if h else "div"} class="step s-{t}"{f" href={chr(34)}{esc(h)}{chr(34)}" if h else ""}>{_icon(t)}'
        f'<div><b>{s}</b><span>{d}</span></div>{"<em>Try it →</em>" if h else ""}</{"a" if h else "div"}>'
        for t, s, d, h in steps)
    return (f'<section class="card rec t-{tone}"><div class=rec-top>{_icon({"good": "ok"}.get(tone, tone))}<div>'
            f'<div class=rec-badge>{badge}</div><p class=rec-head>{head}</p></div></div>'
            f'<div class=rec-viz><div>{profit}</div><div>{cash}</div></div>'
            f'<div class=rec-steps><div class=viz-t>What you can do</div>{lis}'
            f'<button type=button class="step ask" data-ask="Should I take this order?">{_icon("info")}<div><b>Talk it through with your advisor</b>'
            f'<span>Get advice on this exact scenario, with every figure linked to its source.</span></div><em>Ask →</em></button></div></section>')


def volume_sensitivity(kg, price, days, error):
    """Rerun the engine at several monthly volumes so Maya sees how much she can sell on these terms."""
    if error:
        return ""
    kg, price = float(kg), float(price)
    volumes = sorted({max(50, round(kg * m / 50) * 50) for m in (.25, .5, .75, 1, 1.5, 2)} | {kg})
    try:
        rows = [(v, _rerun(v, price, days)) for v in volumes]
    except Exception:  # the sensitivity panel is extra; the main answer stands without it
        return ""
    top = max(max(r["need"] for _, r in rows), 1)
    mtop = max(max(abs(v * (price - r["break_even"])) for v, r in rows), 1)
    trs = []
    for v, r in rows:
        on = abs(v - kg) < .5
        margin = v * (price - r["break_even"])
        if r["low"] < 0:
            status = f'<span class="tag bad">Overdrawn</span><small>low {_gbp0(r["low"])}</small>'
        elif r["need"] > 0:
            status = f'<span class="tag warn">Below cushion</span><small>low {_gbp0(r["low"])}</small>'
        else:
            status = f'<span class="tag good">Safe</span><small>low {_gbp0(r["low"])}</small>'
        fund = (f'<div class=vbar><i style="width:{max(r["need"] / top * 100, 2):.1f}%"></i></div><b>£{r["need"]:,.0f}</b>'
                if r["need"] > 0 else '<span class=ok>None needed</span>')
        trs.append(f'<tr class="{"on" if on else ""}"><td><b>{v:,.0f} kg</b>{" · current" if on else ""}<small>£{v * price:,.0f} sales</small></td>'
                   f'<td><div class="vbar m {"neg" if margin < 0 else ""}"><i style="width:{max(abs(margin) / mtop * 100, 2):.1f}%"></i></div>'
                   f'<b class="{"bad" if margin < 0 else ""}">{_gbp0(margin)}</b></td><td>{status}</td><td>{fund}</td></tr>')
    table = ('<table class=voltab><tr><th>Sell per month</th><th>Yours to keep each month</th><th>Cash</th>'
             f'<th>Extra funding needed</th></tr>{"".join(trs)}</table>')
    return charts.card("How much to sell", "More volume earns more, but ties up more cash",
                       f"Same price (£{price:,.2f}/kg) and payment terms ({float(days):,.0f} days); only the monthly volume changes. "
                       "Each row reruns the full 13-week forecast. Kept = sales minus beans, roasting and bags, before overheads.", table)


DECISION = re.compile(r"\b(deal|order|orders|sell|selling|sold|take|accept|afford|should|volume|quantity|price|pricing|charge|terms|"
                      r"funding|fund|loan|risk|customer|steamline|kg|kilos?|negotiate|break.?even|margin|profit|cash|forecast|simulat\w*)\b", re.I)


def scenario_question(q, kg, price, days):
    """Add the on-screen scenario to a decision question, filling only what the owner didn't say."""
    q = q.strip()
    if not q or not DECISION.search(q):
        return q
    parts = []
    if not re.search(r"\d[\d,]*\s?kg", q, re.I):
        parts.append(f"{float(kg):g} kg per month")
    if not re.search(r"£\s?\d", q):
        parts.append(f"at £{float(price):g}/kg")
    if not re.search(r"\d+\s?days?", q, re.I):
        parts.append(f"paid after {float(days):g} days")
    return f"{q} (Scenario: {', '.join(parts)}.)" if parts else q


def advisor_reply(form):
    """HTML fragment for the advisor chat: the five-part grounded answer for the question in this scenario."""
    q = str(form.get("q", ""))[:500]
    if not q.strip():
        return '<p class=muted>Type a question first.</p>'
    if form.get("ctx", "1") == "1":
        try:
            q = scenario_question(q, form.get("kg", ""), form.get("price", ""), form.get("days", ""))
        except ValueError:
            pass
    try:
        response = ask.answer(q, "owner")
    except Exception:
        response = {"answer": {"text": "No verified answer is available."},
                    "label": ask.unavailable_label("the answer service could not complete the request.")}
    html = render_answer(response)
    html = re.sub(r'<div class=part><div class=ph>(.*?)</div>(<ul>.*?</ul>|<p class=muted>None stated\.</p>)</div>',
                  r'<details class=part><summary class=ph>\1</summary>\2</details>', html, flags=re.S)
    pill = ""
    if form.get("ctx", "1") == "1" and DECISION.search(q):
        try:
            r = _rerun(form.get("kg"), form.get("price"), form.get("days"))
            pill = ('<span class="tag bad">Bank goes overdrawn</span>' if r["low"] < 0 else
                    f'<span class="tag warn">Needs £{r["need"]:,.0f} extra cash</span>' if r["need"] > 0 else
                    '<span class="tag good">Cash stays safe</span>')
            pill = f'<div class=chat-pill>{pill}<small>{float(form.get("kg")):,.0f} kg · £{float(form.get("price")):,.2f}/kg · {float(form.get("days")):,.0f} days</small></div>'
        except Exception:
            pill = ""
    return f'{pill}<p class="muted asked">Asked: {esc(q)}</p>' + html


ADVISOR_QUESTIONS = ["Should I take this order?", "Can I afford these payment terms?",
                     "What price do I need to break even?", "Why did my bank fall while sales grew?"]


def advisor_dock(kg, price, days):
    chips = "".join(f'<button type=button class=chip data-q="{esc(x)}">{esc(x)}</button>' for x in ADVISOR_QUESTIONS)
    return (f'<div class=advisor id=advisor><button type=button class=adv-toggle aria-expanded=false aria-controls=adv-panel>'
            f'Ask your advisor</button><section class=adv-panel id=adv-panel hidden aria-label="Advisor chat">'
            f'<div class=adv-head><div><b>Finance advisor</b><div class=muted>Answers come from your records and the scenario above; '
            f'every figure links to its source. Fiona reviews before you commit.</div></div>'
            f'<button type=button class="adv-close alt" aria-label="Close chat">×</button></div>'
            f'<div class=adv-log aria-live=polite><div class="msg bot">Ask me about this order. I rerun the forecast at '
            f'<b class=ctxv>{float(kg):,.0f} kg/month, £{float(price):,.2f}/kg, paid after {float(days):,.0f} days</b> and explain what it means.</div></div>'
            f'<div class=adv-chips>{chips}</div>'
            f'<label class="muted adv-ctx"><input type=checkbox name=ctx checked> Use the scenario above</label>'
            f'<form class="ask adv-form"><input type=text name=q placeholder="Should I take this order?" autocomplete=off maxlength=500 aria-label="Your question">'
            f'<button>Send</button></form></section></div>')


ADVISOR_JS = """<script>{const d=document.getElementById('advisor');if(d){
const panel=d.querySelector('.adv-panel'),tog=d.querySelector('.adv-toggle'),log=d.querySelector('.adv-log'),
form=d.querySelector('.adv-form'),inp=form.querySelector('input'),ctx=d.querySelector('input[name=ctx]'),K='larkhall-advisor';
const st=JSON.parse(sessionStorage.getItem(K)||'{"open":false,"log":""}');
const save=()=>sessionStorage.setItem(K,JSON.stringify({open:!panel.hidden,log:[...log.querySelectorAll('.msg.saved')].map(m=>m.outerHTML).join('')}));
const show=o=>{panel.hidden=!o;tog.setAttribute('aria-expanded',o);tog.hidden=o;if(o)inp.focus();save()};
if(st.log)log.insertAdjacentHTML('beforeend',st.log);show(st.open);log.scrollTop=log.scrollHeight;
tog.onclick=()=>show(true);d.querySelector('.adv-close').onclick=()=>show(false);
const val=n=>{const r=document.querySelector('form.card input[name='+n+']');return r?r.value:''};
async function send(q){if(!q.trim())return;const u=document.createElement('div');u.className='msg me saved';u.textContent=q;log.append(u);
const b=document.createElement('div');b.className='msg bot saved';b.innerHTML='<span class=muted>Checking the numbers…</span>';log.append(b);
log.scrollTop=log.scrollHeight;inp.value='';
try{const r=await fetch('/simulate/ask',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
body:new URLSearchParams({q,kg:val('kg'),price:val('price'),days:val('days'),ctx:ctx.checked?'1':'0'})});
b.innerHTML=r.ok?await r.text():'<p class=bad>The advisor could not answer just now.</p>'}catch(e){b.innerHTML='<p class=bad>The advisor could not answer just now.</p>'}
log.scrollTop=u.offsetTop-log.offsetTop-8;save()}
form.addEventListener('submit',e=>{e.preventDefault();send(inp.value)});
d.querySelectorAll('.chip').forEach(c=>c.onclick=()=>send(c.dataset.q));
document.querySelectorAll('[data-ask]').forEach(c=>c.onclick=()=>{show(true);send(c.dataset.ask)});}}</script>"""


def simulate_page(query):
    fs = facts()
    base = {k: fs[k] for k in fs if k.startswith("scenario.")}
    if "scenario.assumption.volume" not in base:
        return page("/simulate", "Simulation", "<h1>Simulation &amp; forecasting</h1><p>Run <code>python -m engine</code> first.</p>")
    num = lambda x: f"{float(x):g}"  # noqa: E731
    offer = {k: num(base[f"scenario.assumption.{f}"]["value"]) for k, f in (("kg", "volume"), ("days", "customer_terms"), ("price", "price"))}
    kg, days, price = (num(query.get(k) or offer[k]) for k in ("kg", "days", "price"))
    live, error = base, ""
    if any(k in query for k in ("kg", "days", "price")):
        try:
            from engine.scenario import Drivers, build_facts
            live = {f["id"]: f for f in build_facts(close(), Drivers(price_per_kg=Decimal(price), kg_per_month=Decimal(kg),
                                                                     payment_days=int(float(days))))}
            live = json.loads(json.dumps(live, default=float))
        except Exception as e:  # bad input: keep the engine's own run
            live, error = base, f"Could not run that scenario: {e}"
    if error:
        kg, days, price = offer["kg"], offer["days"], offer["price"]
    v = lambda k: narrator.fmt(live[k]) if k in live else "–"  # noqa: E731
    link = lambda k: f'<a class=n href="/fact?id={quote(k)}">{esc(v(k))}</a>' if k in fs else esc(v(k))  # noqa: E731
    try:
        most = None if error else max_volume_without_funding(price, days)
    except Exception:
        most = None
    most_txt = "–" if most is None else f"{most:,.0f} kg"
    href = lambda **o: "/simulate?" + "&".join(f"{k}={quote(str(o.get(k, offer[k])))}" for k in ("kg", "days", "price"))  # noqa: E731
    presets = [("Order as emailed", href()), ("Half the volume", href(kg=num(float(offer["kg"]) / 2))),
               ("Double the volume", href(kg=num(float(offer["kg"]) * 2))), ("Paid in 30 days", href(days="30")),
               ("Price +£2/kg", href(price=num(float(offer["price"]) + 2)))]
    if most:
        presets.append(("Most you can sell without funding", href(kg=most, days=days, price=price)))
    chips = "".join(f'<a href="{esc(h)}">{esc(t)}</a>' for t, h in presets)
    js = ("<script>document.querySelectorAll('input[type=range]').forEach(r=>{const o=document.getElementById(r.name+'_o');"
          "r.addEventListener('input',()=>o.textContent=o.dataset.pre+Number(r.value).toLocaleString()+o.dataset.post);"
          "r.addEventListener('change',()=>r.form.submit())})</script>")
    body = (f'<div class=eyebrow>Simulation &amp; forecasting · 13-week cash forecast from 1 Dec</div><h1>What if you sell more?</h1>'
            f'<p class=sub>Set how much a new wholesale order would buy, at what price and payment terms. The engine reruns the full '
            f'forecast from your real bank data and projects your cash, sales and margin. Start from the Steamline email or try your own numbers.</p>'
            f'<form class=card><div class=slider>'
            f'<div><label>Volume you would sell per month</label><output id=kg_o data-pre="" data-post=" kg">{float(kg):,.0f} kg</output>'
            f'<input type=range name=kg min=50 max=3000 step=50 value="{esc(kg)}"></div>'
            f'<div><label>Customer pays after</label><output id=days_o data-pre="" data-post=" days">{float(days):,.0f} days</output>'
            f'<input type=range name=days min=0 max=120 step=5 value="{esc(days)}"></div>'
            f'<div><label>Price per kg</label><output id=price_o data-pre="£" data-post="">£{float(price):,.2f}</output>'
            f'<input type=range name=price min=10 max=30 step=0.5 value="{esc(price)}"></div></div>'
            f'<div class=chips>{chips}</div>'
            f'<p class=bad>{esc(error)}</p></form>'
            + (recommendation(live, fs, kg, price, days, most, href) if not error else '')
            + charts.forecast(live, live.get("scenario.assumption.cash_buffer", {}).get("value", 0), ORDER) + volume_sensitivity(kg, price, days, error)
            + terms_sensitivity(kg, price, days, error) +
            '<details class=card><summary><b>Assumptions the engine used</b> <span class=muted>(each one cites its source)</span></summary><table style="margin-top:12px">' + "".join(
                f'<tr><td>{esc(f["label"])}</td><td><a class=n href="/fact?id={quote(k)}">{esc(narrator.fmt(f))}</a></td>'
                f'<td class=muted>{esc(f["method"][:140])}</td></tr>'
                for k, f in sorted(live.items()) if k.startswith("scenario.assumption.")) + "</table></details>"
            + advisor_dock(kg, price, days) + js + ADVISOR_JS + charts.SCRIPT)
    return page("/simulate", "Simulation", body)


def changes_page(query):
    path = OUT / "changes.json"
    c = json.loads(path.read_text()) if path.is_file() else None
    body = ['<div class=eyebrow>This week · new files rerun the whole engine with no code change</div><h1>What changed</h1>',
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
    return page("/facts", "Facts", f'<div class=eyebrow>Engine output</div><h1>Facts ({len(fs)})</h1><div class=card><table><tr><th>id</th><th>label</th><th>value</th><th>sources</th></tr>{rows}</table></div>')


def login_page(query):
    def card(key, color, bullets):
        name, role, _ = USERS[key]
        lis = "".join(f"<li>{b}</li>" for b in bullets)
        return (f'<a class=acct href="/login?as={key}"><div class=av style="background:{color}">{name[0]}</div>'
                f'<h3>{esc(name)}</h3><div class=muted>{esc(role)}</div><ul>{lis}</ul><span class=btn>Sign in as {esc(name.split()[0])}</span></a>')
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Sign in · Larkhall Advisor</title><style>{CSS}</style><main><div class=login>"
            "<div class=logo style='justify-content:center;font-size:20px'><i></i>Larkhall Advisor</div>"
            "<h1 style='margin-top:22px'>Who's signing in?</h1><p class=sub>Your finance manager, supervised by your accountant.</p>"
            "<div class=who2>"
            + card("maya", "linear-gradient(135deg,#8a4b22,#c9884a)", ["Monday overview", "Ask about your business", "Simulation & forecasting"])
            + card("fiona", "linear-gradient(135deg,#2f5d50,#5c9a85)", ["Approval queue", "Ask in accountant mode", "What changed this week"])
            + "</div><p class=muted style='margin-top:26px'>Demo sign-in: no password or real accounts.</p></div></main></html>")


ROUTES = {"/": briefing_page, "/dashboard": dashboard_page, "/fact": fact_page, "/source": source_page, "/fiona": fiona_page,
          "/simulate": simulate_page, "/steamline": simulate_page, "/changes": changes_page, "/facts": facts_page}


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
            rec = records().get(query.get("ref", ""))
            path = (data_root() / rec[0]).resolve() if rec else None
            if not path or not path.is_file() or data_root().resolve() not in path.parents:
                return self.send_error(HTTPStatus.NOT_FOUND)
            kind = "application/pdf" if path.suffix.lower() == ".pdf" else "text/plain; charset=utf-8" if path.suffix.lower() in (
                ".csv", ".txt", ".eml", ".xml", ".md", ".json") else "application/octet-stream"
            return self.send(path.read_bytes(), kind, extra={"Content-Disposition": f'inline; filename="{path.name}"'})
        if parts.path == "/favicon.ico":
            icon = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" '
                    'fill="#8a4b22"/></svg>')
            return self.send(icon, "image/svg+xml")
        if parts.path in ("/ask", "/api/ask"):
            r = ask.answer(query.get("q", query.get("question", "")), "accountant" if query.get("mode") == "accountant" else "owner")
            return self.send(json.dumps(r, default=str), "application/json")
        if parts.path == "/login":
            if query.get("as") in USERS:
                return self.send("", code=HTTPStatus.SEE_OTHER, extra={
                    "Location": USERS[query["as"]][2], "Set-Cookie": f"demo_user={query['as']}; Path=/; SameSite=Lax"})
            return self.send(login_page(query))
        if parts.path == "/steamline":
            return self.send("", code=HTTPStatus.SEE_OTHER, extra={
                "Location": "/simulate" + (f"?{parts.query}" if parts.query else "")})
        if parts.path == "/logout":
            return self.send("", code=HTTPStatus.SEE_OTHER, extra={
                "Location": "/login", "Set-Cookie": "demo_user=; Path=/; Max-Age=0"})
        role = re.search(r"(?:^|;\s*)demo_user=(maya|fiona)", self.headers.get("Cookie", ""))
        _who.role = role[1] if role else None
        if not _who.role and parts.path in ROUTES:
            return self.send("", code=HTTPStatus.SEE_OTHER, extra={"Location": "/login"})
        handler = ROUTES.get(parts.path)
        body = handler(query) if handler else None
        if body is None:
            return self.send_error(HTTPStatus.NOT_FOUND)
        self.send(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode()
        form = {k: v[0] for k, v in parse_qs(raw).items()}
        if self.path == "/decide":
            try:
                decide(form["key"], form["decision"], form.get("note", ""))
            except (KeyError, ValueError):
                return self.send_error(HTTPStatus.BAD_REQUEST)
            return self.send("", code=HTTPStatus.SEE_OTHER, extra={"Location": f'/fiona?show={quote(form.get("show", "pending"))}'})
        if self.path == "/ask":
            try:
                req = json.loads(raw) if raw.strip().startswith("{") else form
                r = ask.answer(str(req.get("question", "")), "accountant" if req.get("mode") == "accountant" else "owner")
            except Exception as e:
                return self.send(json.dumps({"error": str(e)}), "application/json", HTTPStatus.BAD_REQUEST)
            return self.send(json.dumps(r, default=str), "application/json")
        if self.path == "/simulate/ask":
            return self.send(advisor_reply(form))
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
