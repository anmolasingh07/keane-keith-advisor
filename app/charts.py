"""Charts for the briefing, dashboard and Steamline pages: inline SVG, no libraries, every mark links to its fact.

Palette (validated for colour-blind separation on white; amber sits under 3:1, so every chart
carries direct labels and a hover tooltip): roast brown, amber, teal, blue. Status colours stay
for status only (overdue, below buffer).
"""
from __future__ import annotations

import html
import math
import re
from datetime import date, timedelta
from urllib.parse import quote

SERIES = ["#9a3f0c", "#f0a020", "#008f7a", "#3a6fe0"]
OTHER = "#a8a29e"
GOOD, BAD, INK, MUTED, GRID = "#23784a", "#b4401c", "#1c1917", "#78716c", "#ece8e3"
MONTHS = [("2026-09", "Sep"), ("2026-10", "Oct"), ("2026-11", "Nov")]


def esc(s):
    return html.escape(str(s), quote=True)


def gbp(v, sign=False, short=False):
    s = "−" if v < 0 else ("+" if sign and v > 0 else "")
    a = abs(v)
    if short and a >= 1000:
        return f"{s}£{a / 1000:,.1f}k"
    return f"{s}£{a:,.2f}" if not short else f"{s}£{a:,.0f}"


def num(fs, fid, default=None):
    f = fs.get(fid)
    v = f and f.get("value")
    return float(v) if isinstance(v, (int, float)) else default


def fact_href(ids):
    ids = [i for i in ids if i]
    if not ids:
        return None
    return f"/fact?id={quote(ids[0])}" if len(ids) == 1 else f"/facts?ids={quote(','.join(ids))}"


def mark(svg, href, tip):
    """Wrap an SVG mark in a link and a tooltip."""
    t = f' data-tip="{esc(tip)}"' if tip else ""
    return f'<a href="{esc(href)}"{t}>{svg}</a>' if href else f'<g{t}>{svg}</g>'


def ticks(lo, hi, n=4):
    span = (hi - lo) or 1
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = (lo // step) * step
    out, v = [], start
    while v <= hi + step * 0.001:
        if v >= lo - step * 0.001:
            out.append(v)
        v += step
    return out


def legend(items):
    return '<div class=vlegend>' + "".join(
        f'<span><i style="background:{c}"></i>{esc(t)}</span>' for t, c in items) + "</div>"


def card(eyebrow, title, lead, inner, foot=""):
    return (f'<section class="card chapter"><div class=eyebrow>{esc(eyebrow)}</div><h2>{esc(title)}</h2>'
            f'<p class=lead>{lead}</p>{inner}{f"<p class=muted>{foot}</p>" if foot else ""}</section>')


# ---------------------------------------------------------------- sparklines for KPI tiles
def sparkline(values, color=SERIES[0], w=120, h=34):
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    sy = lambda v: h - 4 - (v - lo) / ((hi - lo) or 1) * (h - 8)
    pts = " ".join(f"{i * (w - 8) / (len(values) - 1) + 4:.1f},{sy(v):.1f}" for i, v in enumerate(values))
    lx, ly = pts.split()[-1].split(",")
    return (f'<svg class=spark viewBox="0 0 {w} {h}" aria-hidden=true><polyline points="{pts}" fill=none stroke="{color}" '
            f'stroke-width=2 stroke-linejoin=round stroke-linecap=round /><circle cx="{lx}" cy="{ly}" r=3 fill="{color}"/></svg>')


def month_series(fs, pattern):
    return [v for m, _ in MONTHS if (v := num(fs, pattern.format(m=m))) is not None]


# ---------------------------------------------------------------- chapter 1: the bank, day by day
def bank_timeline(bank, opening, fs):
    """Daily closing balance Sep–Nov with the big single payments called out."""
    if not bank or opening is None:
        return ""
    ref_fact = {}
    for k, f in fs.items():
        if k.startswith("cash_bridge:") and ":bank:" in k:
            for r in f.get("sources", []):
                ref_fact[r] = k
    # Use the engine's classified bank lines (they reconcile to the penny); dates come from each cited bank row.
    when = {}
    for r, rec in (bank or {}).items():
        m = re.search(r"transaction_date: (\d\d)/(\d\d)/(\d{4})", rec[2] or "")
        if m:
            when[r] = date(int(m[3]), int(m[2]), int(m[1]))
    lines = []
    for k, f in fs.items():
        if k.startswith("cash_bridge:") and ":bank:" in k and isinstance(f.get("value"), (int, float)):
            r = (f.get("sources") or [None])[0]
            if r in when:
                lines.append((when[r], f["label"].split(" · ", 1)[-1], float(f["value"]), r))
    if not lines:
        return ""
    lines.sort(key=lambda b: b[0])
    days, bal = {}, opening
    for d, desc, amt, ref in lines:
        bal += amt
        days[d] = bal
    first, last = date(2026, 9, 1), date(2026, 11, 30)
    series, cur, d = [], opening, first
    while d <= last:
        cur = days.get(d, cur)
        series.append((d, cur))
        d += timedelta(days=1)
    big = sorted((b for b in lines if b[2] <= -1500), key=lambda b: b[2])[:5]
    W, H, L, R, T, B = 960, 320, 64, 16, 28, 34
    lo = min(0, min(v for _, v in series))
    hi = max(v for _, v in series) * 1.08
    sx = lambda d: L + (d - first).days / (last - first).days * (W - L - R)
    sy = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    grid = "".join(f'<line x1={L} x2={W - R} y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID}"/>'
                   f'<text x={L - 8} y="{sy(t) + 4:.1f}" text-anchor=end class=ax>{gbp(t, short=True)}</text>'
                   for t in ticks(lo, hi))
    months = "".join(f'<line x1="{sx(date(2026, m, 1)):.1f}" x2="{sx(date(2026, m, 1)):.1f}" y1={T} y2={H - B} stroke="{GRID}" stroke-dasharray="3 3"/>'
                     f'<text x="{sx(date(2026, m, 15)):.1f}" y={H - 12} text-anchor=middle class=ax>{n}</text>'
                     for m, n in ((9, "September"), (10, "October"), (11, "November")))
    path = " ".join(f"{'M' if i == 0 else 'L'}{sx(d):.1f},{sy(v):.1f}" for i, (d, v) in enumerate(series))
    area = f"{path} L{sx(last):.1f},{sy(lo):.1f} L{sx(first):.1f},{sy(lo):.1f} Z"
    hits = "".join(mark(f'<rect x="{sx(d) - 5:.1f}" y={T} width=10 height={H - T - B} fill=transparent />', None,
                        f"{d:%a %d %b}: balance {gbp(v)}") for d, v in series)
    calls = []
    for i, (d, desc, amt, ref) in enumerate(sorted(big, key=lambda b: b[0])):
        x, y = sx(d), sy(days[d])
        name = desc.split()[0].title()
        dy = -30 if i % 2 == 0 else 34
        calls.append(mark(f'<circle cx="{x:.1f}" cy="{y:.1f}" r=5 fill="{BAD}" stroke="#fff" stroke-width=2 />'
                          f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y + (6 if dy > 0 else -6):.1f}" y2="{y + dy * .6:.1f}" stroke="{MUTED}"/>'
                          f'<text x="{x:.1f}" y="{y + dy:.1f}" text-anchor=middle class=call>{esc(name)} {gbp(float(amt), short=True)}</text>',
                          fact_href([ref_fact.get(ref)]), f"{d:%d %b} · {desc}: {gbp(float(amt))}"))
    end = series[-1]
    svg = (f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="Daily bank balance, September to November">'
           f'<defs><linearGradient id=bankfill x1=0 x2=0 y1=0 y2=1><stop offset=0 stop-color="{SERIES[0]}" stop-opacity=.22 />'
           f'<stop offset=1 stop-color="{SERIES[0]}" stop-opacity=0 /></linearGradient></defs>{grid}{months}'
           f'<path d="{area}" fill="url(#bankfill)"/><path d="{path}" fill=none stroke="{SERIES[0]}" stroke-width=2.2 stroke-linejoin=round />'
           f'{hits}{"".join(calls)}<circle cx="{sx(end[0]):.1f}" cy="{sy(end[1]):.1f}" r=5 fill="{SERIES[0]}"/>'
           f'<text x="{sx(end[0]) - 8:.1f}" y="{sy(end[1]) - 12:.1f}" text-anchor=end class=lab>30 Nov {gbp(end[1])}</text>'
           f'<text x="{L + 4}" y="{T - 8}" class=lab>Opened 1 Sep at {gbp(opening)}</text></svg>')
    return card("Chapter 1 · Your bank, day by day", "The balance saw-tooths down as big supplier bills land",
                "Each red dot is one of the five biggest single payments. Hover the line for any day's balance; click a dot for the bank row.", svg)


# ---------------------------------------------------------------- chapter 2: where sales come from
CHANNELS = [("wholesale", "Cafés (wholesale)"), ("stripe", "Online shop"), ("market", "Saturday market"), ("export", "Halfmoon export")]


def revenue_mix(fs):
    data = [(n, [num(fs, f"pnl.{m}.revenue.{c}", 0) for c, _ in CHANNELS], m) for m, n in MONTHS]
    if not any(sum(v) for _, v, _ in data):
        return ""
    W, H, L, R, T, B = 960, 300, 64, 200, 26, 34
    hi = max(sum(v) for _, v, _ in data) * 1.12
    sy = lambda v: T + (hi - v) / hi * (H - T - B)
    bw, gap = 120, (W - L - R - 3 * 120) / 3
    grid = "".join(f'<line x1={L} x2={W - R} y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID}"/>'
                   f'<text x={L - 8} y="{sy(t) + 4:.1f}" text-anchor=end class=ax>{gbp(t, short=True)}</text>' for t in ticks(0, hi))
    bars = []
    for i, (name, vals, m) in enumerate(data):
        x, base = L + gap / 2 + i * (bw + gap), 0.0
        total = sum(vals)
        for j, ((c, label), v) in enumerate(zip(CHANNELS, vals)):
            if v <= 0:
                continue
            y0, y1 = sy(base), sy(base + v)
            h = max(y0 - y1 - 2, 1)
            txt = (f'<text x="{x + bw / 2:.1f}" y="{y1 + h / 2 + 4:.1f}" text-anchor=middle class="in{" dark" if j == 1 else ""}">{gbp(v, short=True)}</text>'
                   if h > 18 else "")
            bars.append(mark(f'<rect x="{x:.1f}" y="{y1 + 1:.1f}" width={bw} height="{h:.1f}" rx=3 fill="{SERIES[j]}"/>{txt}',
                             fact_href([f"pnl.{m}.revenue.{c}"]), f"{name} · {label}: {gbp(v)} ({v / total:.0%})"))
            base += v
        bars.append(f'<text x="{x + bw / 2:.1f}" y="{sy(total) - 8:.1f}" text-anchor=middle class=lab>{gbp(total)}</text>'
                    f'<text x="{x + bw / 2:.1f}" y={H - 12} text-anchor=middle class=ax>{name}</text>')
    lx, last = W - R + 16, data[-1][1]
    base, labels = 0.0, []
    for j, ((c, label), v) in enumerate(zip(CHANNELS, last)):
        labels.append((sy(base + v / 2), label, v, j))
        base += v
    ys = []
    for y, *_ in labels:
        ys.append(max(y, (ys[-1] - 18) if ys else y) if ys and abs(ys[-1] - y) < 18 else y)
    side = "".join(f'<circle cx={lx} cy="{y:.1f}" r=5 fill="{SERIES[j]}"/><text x={lx + 10} y="{y + 4:.1f}" class=ax>{esc(label)} · {v / sum(last):.0%}</text>'
                   for (_, label, v, j), y in zip(labels, ys))
    svg = (f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="Revenue by channel, September to November">'
           f'{grid}{"".join(bars)}{side}</svg>')
    grow = (data[-1][1][0] - data[0][1][0])
    lead = (f"Sales grew {gbp(sum(data[-1][1]) - sum(data[0][1]))} from September to November. "
            f"Cafés are the engine: {sum(data[-1][1]) and data[-1][1][0] / sum(data[-1][1]):.0%} of November sales"
            f"{f', up {gbp(grow)} since September' if grow > 0 else ''}. Labels on the right are November's mix.")
    return card("Chapter 2 · Where your sales come from", "Cafés carry the growth; the online shop is a strong second",
                lead, svg + legend([(l, SERIES[j]) for j, (_, l) in enumerate(CHANNELS)]))


# ---------------------------------------------------------------- chapter 3: cash in vs cash out each month
OUT_GROUPS = [("Green coffee", ("Green suppliers", "Transfer fees"), SERIES[0]),
              ("Staff", ("Payroll",), SERIES[1]),
              ("Running costs", ("Suppliers", "Direct expenses", "Debit card", "Card settlement"), SERIES[3]),
              ("One-offs: grinder, loan, VAT, insurance", None, OTHER)]


def cash_in_out(fs):
    rows = []
    for m, name in MONTHS:
        ins, outs = 0.0, {g: [0.0, []] for g, *_ in OUT_GROUPS}
        for k, f in fs.items():
            if not k.startswith(f"cash_bridge:{m}:bank:") or not isinstance(f.get("value"), (int, float)):
                continue
            cat, v = f["label"].split(" · ")[0], float(f["value"])
            if v >= 0:
                ins += v
                continue
            g = next((g for g, cats, _ in OUT_GROUPS if cats and cat in cats), OUT_GROUPS[-1][0])
            outs[g][0] += -v
            outs[g][1].append(k)
        rows.append((name, ins, outs))
    if not any(r[1] for r in rows):
        return ""
    W, H, L, R, T, B = 960, 340, 64, 16, 20, 30
    hi = max(max(r[1], sum(o[0] for o in r[2].values())) for r in rows) * 1.1
    mid = T + (H - T - B) / 2
    s = (H - T - B) / 2 / hi
    bw, gap = 150, (W - L - R - 3 * 150) / 3
    grid = (f'<line x1={L} x2={W - R} y1="{mid:.1f}" y2="{mid:.1f}" stroke="{INK}" />'
            f'<text x={L - 8} y="{mid - 8:.1f}" text-anchor=end class=ax>in ↑</text><text x={L - 8} y="{mid + 16:.1f}" text-anchor=end class=ax>out ↓</text>')
    bars = []
    for i, (name, ins, outs) in enumerate(rows):
        x = L + gap / 2 + i * (bw + gap)
        bars.append(mark(f'<rect x="{x:.1f}" y="{mid - ins * s:.1f}" width={bw} height="{ins * s - 1:.1f}" rx=3 fill="{SERIES[2]}"/>'
                         f'<text x="{x + bw / 2:.1f}" y="{mid - ins * s - 8:.1f}" text-anchor=middle class=lab>{gbp(ins, short=True)} in</text>',
                         None, f"{name}: money in {gbp(ins)}"))
        y = mid + 1
        for g, _, color in OUT_GROUPS:
            v, ids = outs[g]
            if v <= 0:
                continue
            h = max(v * s - 2, 1)
            txt = f'<text x="{x + bw / 2:.1f}" y="{y + h / 2 + 4:.1f}" text-anchor=middle class="in{" dark" if color in (SERIES[1], OTHER) else ""}">{gbp(v, short=True)}</text>' if h > 16 else ""
            bars.append(mark(f'<rect x="{x:.1f}" y="{y:.1f}" width={bw} height="{h:.1f}" rx=3 fill="{color}"/>{txt}',
                             fact_href(ids) if len(ids) <= 40 else None, f"{name} · {g}: {gbp(v)}"))
            y += h + 2
        net = ins - sum(o[0] for o in outs.values())
        bars.append(f'<text x="{x + bw / 2:.1f}" y="{y + 18:.1f}" text-anchor=middle class=lab style="fill:{GOOD if net >= 0 else BAD}">{name}: net {gbp(net, sign=True)}</text>')
    svg = f'<svg class=viz viewBox="0 0 {W} {H + 10}" role=img aria-label="Money in and out by month">{grid}{"".join(bars)}</svg>'
    return card("Chapter 3 · Money in vs money out", "Every month, green coffee is the biggest block of cash leaving",
                "Teal is cash received. Below the line is cash paid, split into what it paid for. Hover any block.",
                svg + legend([("Money in", SERIES[2])] + [(g, c) for g, _, c in OUT_GROUPS]))


# ---------------------------------------------------------------- chapter 4: profit to cash, vertical waterfall
def waterfall(steps, end):
    if not steps:
        return ""
    allrows = list(steps) + ([("Change in bank", end, ["cash_bridge.movement"])] if end is not None else [])
    run, pts = 0.0, [0.0]
    for _, v, _ in steps:
        run += v
        pts.append(run)
    lo, hi = min(pts + [end or 0, 0]) * 1.12, max(pts) * 1.1
    n = len(allrows)
    W, H, L, R, T, B = 960, 380, 64, 10, 24, 92
    slot = (W - L - R) / n
    bw = slot * .62
    sy = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    grid = "".join(f'<line x1={L} x2={W - R} y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID if t else INK}"/>'
                   f'<text x={L - 8} y="{sy(t) + 4:.1f}" text-anchor=end class=ax>{gbp(t, short=True)}</text>' for t in ticks(lo, hi))
    out, run = [], 0.0
    for i, (label, v, ids) in enumerate(allrows):
        final = i == n - 1 and end is not None
        a, b = (0, v) if final else (run, run + v)
        x = L + i * slot + (slot - bw) / 2
        y0, y1 = sy(max(a, b)), sy(min(a, b))
        color = SERIES[0] if final else (GOOD if v >= 0 else "#d9774f")
        out.append(mark(f'<rect x="{x:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(y1 - y0, 1.5):.1f}" rx=3 fill="{color}"/>'
                        f'<text x="{x + bw / 2:.1f}" y="{(y0 - 6) if v >= 0 else (y1 + 14):.1f}" text-anchor=middle class=lab>{gbp(v, sign=True, short=True)}</text>',
                        fact_href(ids), f"{label}: {gbp(v, sign=True)}"))
        if not final and i < n - 1:
            out.append(f'<line x1="{x + bw:.1f}" x2="{x + slot:.1f}" y1="{sy(b):.1f}" y2="{sy(b):.1f}" stroke="{MUTED}" stroke-dasharray="2 2"/>')
        words, lines_, cur = label.split(), [], ""
        for w_ in words:
            if len(cur) + len(w_) > 12 and cur:
                lines_.append(cur)
                cur = w_
            else:
                cur = f"{cur} {w_}".strip()
        lines_.append(cur)
        out.append("".join(f'<text x="{x + bw / 2:.1f}" y="{H - B + 18 + k * 14:.1f}" text-anchor=middle class=ax>{esc(t)}</text>'
                           for k, t in enumerate(lines_[:4])))
        if not final:
            run = b
    svg = f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="Profit to cash waterfall">{grid}{"".join(out)}</svg>'
    return card("Chapter 4 · From profit to cash", "You made a profit. Here is where the cash went",
                "Start with the operating profit on the left; each orange step is something that held cash back. The brown bar on the right is the bank's actual change, and the steps add up to it.",
                svg + legend([("Adds cash", GOOD), ("Holds cash back", "#d9774f"), ("Change in bank", SERIES[0])]))


# ---------------------------------------------------------------- chapter 5: who owes you
def receivables(fs):
    cafes = {}
    for k, f in fs.items():
        m = re.fullmatch(r"receivables\.([a-z0-9_]+)\.\d{4}-\d{2}-\d{2}\.(outstanding|overdue|days-outstanding)", k)
        if m and isinstance(f.get("value"), (int, float)):
            c = cafes.setdefault(m[1], {"name": f["label"].split(":")[0], "ids": {}})
            c[m[2]] = float(f["value"])
            c["ids"][m[2]] = k
    rows = [c for c in cafes.values() if c.get("outstanding", 0) > 0]
    if not rows:
        return ""
    rows.sort(key=lambda c: (-c.get("overdue", 0), -c["outstanding"]))
    rows = rows[:10]
    W, L, R, rh = 960, 210, 150, 34
    H = 30 + rh * len(rows)
    hi = max(c["outstanding"] for c in rows) * 1.05
    sx = lambda v: v / hi * (W - L - R)
    out = []
    for i, c in enumerate(rows):
        y, od = 16 + i * rh, c.get("overdue", 0)
        cur = c["outstanding"] - od
        days = c.get("days-outstanding")
        out.append(f'<text x={L - 12} y="{y + 15:.1f}" text-anchor=end class=lab>{esc(c["name"])}</text>')
        if od > 0:
            out.append(mark(f'<rect x={L} y={y} width="{max(sx(od) - 1, 1):.1f}" height=22 rx=3 fill="{BAD}"/>',
                            fact_href([c["ids"].get("overdue")]), f'{c["name"]}: {gbp(od)} overdue'))
        if cur > 0:
            out.append(mark(f'<rect x="{L + sx(od) + (1 if od else 0):.1f}" y={y} width="{max(sx(cur) - 1, 1):.1f}" height=22 rx=3 fill="#e7c9a9"/>',
                            fact_href([c["ids"].get("outstanding")]), f'{c["name"]}: {gbp(cur)} not yet due'))
        tag = f' · oldest {int(days)} days' if days is not None else ""
        out.append(f'<text x="{L + sx(c["outstanding"]) + 8:.1f}" y="{y + 15:.1f}" class=ax>{gbp(c["outstanding"])}{tag}</text>')
    total_od = sum(c.get("overdue", 0) for c in cafes.values())
    svg = f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="What each café owes">{"".join(out)}</svg>'
    return card("Chapter 5 · Who owes you", f"{gbp(total_od)} is overdue, most of it from two cafés",
                "Red is past the café's payment terms; sand is invoiced but not yet due. Ranked by how much is overdue.",
                svg + legend([("Overdue", BAD), ("Not yet due", "#e7c9a9")]))


# ---------------------------------------------------------------- chapter 6: what each kg earns
def unit_economics(fs):
    price = 19.50
    g = num(fs, "unit_economics.roasted_coffee")
    if g is None:
        return ""
    chans = [("wholesale", "Cafés"), ("stripe", "Online shop"), ("market", "Market beans")]
    parts = [("Green coffee (roasted kg)", SERIES[0]), ("Bag", SERIES[1]), ("Payment fees", SERIES[3]), ("You keep", SERIES[2])]
    W, L, R, rh = 960, 150, 20, 46
    H = 34 + rh * len(chans)
    sx = lambda v: v / price * (W - L - R)
    out = [f'<text x={L} y=14 class=ax>£0</text><text x={W - R} y=14 text-anchor=end class=ax>{gbp(price)} price guide per kg</text>']
    for i, (c, name) in enumerate(chans):
        y = 24 + i * rh
        vals = [g, num(fs, f"unit_economics.{c}.packaging", 0), num(fs, f"unit_economics.{c}.fees", 0), num(fs, f"unit_economics.{c}.margin", 0)]
        ids = ["unit_economics.roasted_coffee", f"unit_economics.{c}.packaging", f"unit_economics.{c}.fees", f"unit_economics.{c}.margin"]
        out.append(f'<text x={L - 12} y="{y + 19:.1f}" text-anchor=end class=lab>{esc(name)}</text>')
        x = L
        for (pname, color), v, fid in zip(parts, vals, ids):
            if v <= 0:
                continue
            w = max(sx(v) - 2, 1)
            txt = f'<text x="{x + w / 2:.1f}" y="{y + 19:.1f}" text-anchor=middle class="in{" dark" if color == SERIES[1] else ""}">{gbp(v)}</text>' if w > 52 else ""
            out.append(mark(f'<rect x="{x:.1f}" y={y} width="{w:.1f}" height=28 rx=3 fill="{color}"/>{txt}',
                            fact_href([fid]), f"{name} · {pname}: {gbp(v)} per kg"))
            x += w + 2
    svg = f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="What each kilo earns by channel">{"".join(out)}</svg>'
    return card("Chapter 6 · What each kilo earns", "About half of every £19.50 kilo is yours to keep",
                "One kilo sold at the wholesale price guide, split into what it costs and what is left. Small costs (bags, fees) barely show; green coffee is the lever.",
                svg + legend(parts))


# ---------------------------------------------------------------- Steamline: forecast lines
def forecast(live, buffer):
    weeks = sorted({m[1] for k in live if (m := re.match(r"scenario\.steamline\.week_(\d+)\.closing", k))})
    if not weeks:
        return ""
    base = [live.get(f"scenario.baseline.week_{w}.closing", {}).get("value", 0) for w in weeks]
    with_ = [live[f"scenario.steamline.week_{w}.closing"]["value"] for w in weeks]
    W, H, L, R, T, B = 960, 320, 64, 150, 20, 34
    lo = min(0, min(base + with_)) * 1.1
    hi = max(base + with_ + [buffer]) * 1.1
    n = len(weeks)
    start = date(2026, 12, 1)
    sx = lambda i: L + i / (n - 1) * (W - L - R)
    sy = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    grid = "".join(f'<line x1={L} x2={W - R} y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID if t else INK}"/>'
                   f'<text x={L - 8} y="{sy(t) + 4:.1f}" text-anchor=end class=ax>{gbp(t, short=True)}</text>' for t in ticks(lo, hi))
    xs = "".join(f'<text x="{sx(i):.1f}" y={H - 12} text-anchor=middle class=ax>{(start + timedelta(days=7 * (i + 1) - 1)):%d %b}</text>'
                 for i in range(0, n, 2))
    zone = (f'<rect x={L} y="{sy(buffer):.1f}" width={W - L - R} height="{sy(lo) - sy(buffer):.1f}" fill="{BAD}" opacity=.07 />'
            f'<line x1={L} x2={W - R} y1="{sy(buffer):.1f}" y2="{sy(buffer):.1f}" stroke="{BAD}" stroke-dasharray="5 4"/>'
            f'<text x={L + 8} y="{sy(buffer) - 6:.1f}" class=ax style="fill:{BAD}">Safety buffer {gbp(buffer, short=True)}</text>')
    line = lambda vals, c, wdt, dash="": (f'<path d="{" ".join(f"{chr(77) if i == 0 else chr(76)}{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(vals))}" '
                                         f'fill=none stroke="{c}" stroke-width={wdt} {dash} stroke-linejoin=round />')
    gapfill = ("M" + " L".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(base)) + " L" +
               " L".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in reversed(list(enumerate(with_)))) + " Z")
    dots = "".join(mark(f'<rect x="{sx(i) - 18:.1f}" y={T} width=36 height={H - T - B} fill=transparent />'
                        f'<circle cx="{sx(i):.1f}" cy="{sy(s):.1f}" r=4 fill="{BAD if s < buffer else SERIES[0]}" stroke="#fff" stroke-width=1.5 />',
                        None, f"Week of {(start + timedelta(days=7 * i)):%d %b}: with Steamline {gbp(s)} · without {gbp(b)}")
                   for i, (b, s) in enumerate(zip(base, with_)))
    k = min(range(n), key=lambda i: with_[i])
    labels = (f'<text x={W - R + 8} y="{sy(base[-1]) + 4:.1f}" class=lab style="fill:{MUTED}">Without {gbp(base[-1], short=True)}</text>'
              f'<text x={W - R + 8} y="{sy(with_[-1]) + 4:.1f}" class=lab style="fill:{SERIES[0]}">With {gbp(with_[-1], short=True)}</text>'
              f'<text x="{sx(k):.1f}" y="{sy(with_[k]) + 22:.1f}" text-anchor=middle class=call style="fill:{BAD}">Lowest week {gbp(with_[k], short=True)}</text>')
    svg = (f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="13-week bank forecast with and without Steamline">'
           f'{grid}{zone}<path d="{gapfill}" fill="{SERIES[0]}" opacity=.12 />{line(base, OTHER, 2, "stroke-dasharray=\"6 4\"")}'
           f'{line(with_, SERIES[0], 2.6)}{dots}{xs}{labels}</svg>')
    return ('<div class="card chapter"><div class=eyebrow>13-week forecast</div><h2>Where the bank goes, week by week</h2>'
            '<p class=lead>The shaded wedge is the cash the deal ties up: you buy and roast beans weeks before Steamline pays. '
            'Red dots are weeks below the safety buffer.</p>'
            f'{svg}{legend([("With Steamline", SERIES[0]), ("Without Steamline", OTHER), ("Cash tied up by the deal", "#e9d7cc"), ("Below safety buffer", BAD)])}</div>')


def terms_sensitivity(rows, current_days):
    """rows: [(days, extra_funding, lowest_balance)] from the engine. Bars show the funding each term length needs."""
    if not rows:
        return ""
    W, L, R, rh = 960, 120, 210, 34
    H = 20 + rh * len(rows)
    hi = max(max(r[1] for r in rows), 1) * 1.1
    out = []
    for i, (d, need, low) in enumerate(rows):
        y = 10 + i * rh
        on = abs(d - current_days) < .5
        w = need / hi * (W - L - R)
        out.append(f'<text x={L - 12} y="{y + 16:.1f}" text-anchor=end class=lab style="font-weight:{700 if on else 500}">{int(d)} days</text>')
        if need > 0:
            out.append(mark(f'<rect x={L} y={y} width="{max(w, 2):.1f}" height=22 rx=3 fill="{BAD if on else "#e3a58f"}"/>', None,
                            f"Paid after {int(d)} days: extra funding {gbp(need)}; lowest balance {gbp(low)}"))
            out.append(f'<text x="{L + max(w, 2) + 8:.1f}" y="{y + 16:.1f}" class=ax>{gbp(need)} needed · low {gbp(low, short=True)}</text>')
        else:
            out.append(f'<text x={L} y="{y + 16:.1f}" class=lab style="fill:{GOOD}">✓ No extra funding · low {gbp(low, short=True)}</text>')
    svg = f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="Extra funding needed by payment terms">{"".join(out)}</svg>'
    return card("Negotiate the terms", "How fast Steamline pays decides whether you need funding",
                "Same volume and price; only the payment terms change. Each row is a full engine rerun. Bold is the current setting.", svg)





CSS = """
.chapter h2{margin:6px 0 4px;font-size:22px;letter-spacing:-.01em}
.chapter .lead{color:var(--muted);margin:0 0 14px;max-width:70ch}
.viz{width:100%;height:auto;display:block;overflow:visible;font-family:inherit}
.viz .ax{font-size:12px;fill:#78716c}.viz .lab{font-size:13px;fill:#1c1917;font-weight:600}
.viz .call{font-size:12px;fill:#44403c;font-weight:600}.viz .in{font-size:12px;fill:#fff;font-weight:600}.viz .in.dark{fill:#1c1917}
.viz a,.viz [data-tip]{cursor:pointer}.viz a:hover rect,.viz a:hover circle{filter:brightness(1.12)}
.vlegend{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:10px;font-size:13px;color:#57534e}
.vlegend i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.spark{display:block;width:100%;max-width:140px;height:34px;margin-top:8px}
.vtip{position:fixed;pointer-events:none;background:#1c1917;color:#fff;font-size:13px;padding:7px 10px;border-radius:7px;
  box-shadow:0 6px 20px rgba(0,0,0,.18);z-index:50;max-width:320px;opacity:0;transition:opacity .08s}
.chapnav{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 18px}
.chapnav a{font-size:13px;padding:6px 12px;border-radius:999px;background:#fff;border:1px solid var(--line);color:var(--ink);text-decoration:none}
.chapnav a:hover{border-color:var(--brand2)}
@media (max-width:640px){.viz .ax,.viz .call,.viz .in{font-size:15px}.viz .lab{font-size:16px}}
@media (prefers-reduced-motion:reduce){.vtip{transition:none}}
.mini{display:block;width:100%;height:auto;margin-top:12px;overflow:visible}
.mini .mv{font-size:10.5px;font-weight:700;fill:#44403c}.mini .ml{font-size:10px;fill:#78716c}.mini .mg{font-size:10.5px;font-weight:700}
"""

SCRIPT = """<div class=vtip id=vtip role=status></div><script>{const t=document.getElementById('vtip');
document.addEventListener('mouseover',e=>{const m=e.target.closest('[data-tip]');if(!m){t.style.opacity=0;return}t.textContent=m.dataset.tip;t.style.opacity=1});
document.addEventListener('mousemove',e=>{const x=Math.min(e.clientX+14,innerWidth-t.offsetWidth-8);t.style.left=x+'px';t.style.top=(e.clientY+16)+'px'});
document.addEventListener('mouseleave',()=>t.style.opacity=0)}</script>"""


# ---------------------------------------------------------------- shared: dated bank lines from the engine
def dated_bank_lines(records, fs):
    """[(date, category, description, amount, fact_id)] from the engine's classified bank facts, dated from their cited rows."""
    when = {}
    for r, rec in (records or {}).items():
        m = re.search(r"transaction_date: (\d\d)/(\d\d)/(\d{4})", rec[2] or "")
        if m:
            when[r] = date(int(m[3]), int(m[2]), int(m[1]))
    out = []
    for k, f in fs.items():
        if k.startswith("cash_bridge:") and ":bank:" in k and isinstance(f.get("value"), (int, float)):
            r = (f.get("sources") or [None])[0]
            if r in when:
                cat, _, desc = f["label"].partition(" · ")
                out.append((when[r], cat, desc, float(f["value"]), k))
    return sorted(out, key=lambda x: x[0])


def daily_balance(lines, opening, first=date(2026, 9, 1), last=date(2026, 11, 30)):
    bal, by_day = opening, {}
    for d, _, _, amt, _ in lines:
        bal += amt
        by_day[d] = bal
    series, cur, d = [], opening, first
    while d <= last:
        cur = by_day.get(d, cur)
        series.append((d, cur))
        d += timedelta(days=1)
    return series
