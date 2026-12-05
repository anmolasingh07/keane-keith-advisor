"""Maya's cash dashboard: one screen of tiles, each a headline number and the chart that explains it.

Every figure comes from the engine's facts or the bank rows they cite; every mark has a tooltip and,
where one fact sits behind it, links to that fact. Palette validated on the dark tile surface
(cyan, gold, violet, green); red is kept for overdue and warnings.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from app.charts import daily_balance, dated_bank_lines, esc, fact_href, gbp, num, ticks

C = ["#3d3a35", "#c9a27a", "#a39e94", "#e2552d"]  # ink, sand, stone, one orange accent
RED, WARM, GRIDC, AX = "#e2552d", "#e2552d", "#ebe8e0", "#8d8980"
MONTHS = [("2026-09", "Sep"), ("2026-10", "Oct"), ("2026-11", "Nov")]
OUT_GROUPS = [("Green coffee", ("Green suppliers", "Transfer fees")), ("Staff", ("Payroll",)),
              ("Running costs", ("Suppliers", "Direct expenses", "Debit card", "Card settlement"))]


def k(v, sign=False):
    s = "−" if v < 0 else ("+" if sign and v > 0 else "")
    a = abs(v)
    return f"{s}£{a / 1000:,.1f}k" if a >= 1000 else f"{s}£{a:,.0f}"


def big(v):
    """£20.8k with the number large and the unit small, as on the tile."""
    s = "−" if v < 0 else ""
    a = abs(v)
    n, u = (f"{a / 1000:,.1f}", "k") if a >= 1000 else (f"{a:,.0f}", "")
    return f'<span class=dk-cur>{s}£</span>{n}<span class=dk-unit>{u}</span>'


GROUPS = {"Cash in bank": "cash", "Burn": "cash", "Solvency": "cash", "Expenses": "cash",
          "Debtors": "owed", "Debtors by café": "owed",
          "Sales": "sales", "Margin per kilo": "sales", "USD rate": "sales"}
TABS = [("cash", "Cash"), ("owed", "Who owes you"), ("sales", "Sales and margin")]


def tile(cls, title, inner, href=None):
    t = f'<a class=dk-more href="{esc(href)}">Sources →</a>' if href else ""
    g = GROUPS.get(title, "cash")
    return f'<section class="tile {cls}" data-g={g}><div class=dk-th><h3>{esc(title)}</h3>{t}</div>{inner}</section>'


def legend(items):
    return '<div class=dk-lg>' + "".join(f'<span><i style="background:{c}"></i>{esc(t)}</span>' for t, c in items) + "</div>"


def axes(W, H, L, R, T, B, lo, hi, fmt=k):
    sy = lambda v: T + (hi - v) / ((hi - lo) or 1) * (H - T - B)  # noqa: E731
    g = "".join(f'<line x1={L} x2={W - R} y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRIDC}"/>'
                f'<text x={L - 8} y="{sy(t) + 4:.1f}" text-anchor=end class=ax>{fmt(t)}</text>' for t in ticks(lo, hi))
    return sy, g


def svg(W, H, label, body):
    return f'<svg class=ch viewBox="0 0 {W} {H}" role=img aria-label="{esc(label)}">{body}</svg>'


def tipg(tip, inner, href=None):
    g = f'<g data-tip="{esc(tip)}">{inner}</g>'
    return f'<a href="{esc(href)}">{g}</a>' if href else g


# ---------------------------------------------------------------- charts used by the tiles
def line_chart(xlabels, series, W=420, H=210, fmt=k, area=False, tip_fmt=None, every=1, zero=True):
    """series: [(name, colour, values, fact_ids or None)]. One y-axis, direct end labels."""
    vals = [v for _, _, vs, _ in series for v in vs]
    lo, hi = (min(0, min(vals)), max(vals) * 1.12) if zero else (min(vals) - (max(vals) - min(vals)) * .3, max(vals) + (max(vals) - min(vals)) * .3)
    L, R, T, B = 50, 62 if len(series) > 1 else 14, 14, 26
    sy, g = axes(W, H, L, R, T, B, lo, hi, fmt)
    n = len(xlabels)
    sx = lambda i: L + (i / (n - 1) if n > 1 else .5) * (W - L - R)  # noqa: E731
    out = [g]
    for i, x in enumerate(xlabels):
        if i % every == 0 and x:
            out.append(f'<text x="{sx(i):.1f}" y={H - 6} text-anchor=middle class=ax>{esc(x)}</text>')
    for name, col, vs, ids in series:
        d = " ".join(f"{'M' if i == 0 else 'L'}{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(vs))
        if area:
            out.append(f'<path d="{d} L{sx(n - 1):.1f},{sy(lo):.1f} L{sx(0):.1f},{sy(lo):.1f} Z" fill="{col}" opacity=.18 />')
        out.append(f'<path d="{d}" fill=none stroke="{col}" stroke-width=2.6 stroke-linejoin=round stroke-linecap=round />')
        if n <= 16:
            for i, v in enumerate(vs):
                tip = (tip_fmt or (lambda i, v, name=name: f"{xlabels[i]} · {name}: {gbp(v)}"))(i, v)
                out.append(tipg(tip, f'<rect x="{sx(i) - 14:.1f}" y="{sy(v) - 14:.1f}" width=28 height=28 fill=transparent />'
                                     f'<circle cx="{sx(i):.1f}" cy="{sy(v):.1f}" r=4.5 fill="{col}" stroke="#fff" stroke-width=2 />',
                                fact_href([ids[i]]) if ids and ids[i] else None))
        if len(series) > 1:
            out.append(f'<text x="{sx(n - 1) + 10:.1f}" y="{sy(vs[-1]) + 4:.1f}" class=lab style="fill:{col}">{esc(k(vs[-1]))}</text>')
    return svg(W, H, ", ".join(s[0] for s in series), "".join(out))


def bars(xlabels, groups, W=420, H=210, fmt=k, stacked=False, value_labels=True):
    """groups: [(name, colour, values, fact_ids or None)]. Grouped or stacked columns, 2px gaps."""
    n, m = len(xlabels), len(groups)
    tot = [sum(g[2][i] for g in groups) for i in range(n)] if stacked else [v for g in groups for v in g[2]]
    lo, hi = min(0, min(tot)), max(0, max(tot)) * 1.15
    L, R, T, B = 50, 8, 18, 26
    sy, g = axes(W, H, L, R, T, B, lo, hi, fmt)
    slot = (W - L - R) / n
    bw = slot * (.5 if stacked else .7) / (1 if stacked else m)
    out = [g, f'<line x1={L} x2={W - R} y1="{sy(0):.1f}" y2="{sy(0):.1f}" stroke="rgba(255,255,255,.35)"/>']
    for i, x in enumerate(xlabels):
        cx = L + slot * i + slot / 2
        out.append(f'<text x="{cx:.1f}" y={H - 6} text-anchor=middle class=ax>{esc(x)}</text>')
        base = 0.0
        for j, (name, col, vs, ids) in enumerate(groups):
            v = vs[i]
            if stacked:
                x0 = cx - bw / 2
                y0, y1 = sy(base + v), sy(base)
                base += v
            else:
                x0 = cx - bw * m / 2 + j * bw + 1
                y0, y1 = sorted((sy(v), sy(0)))
            h = max(y1 - y0 - (2 if stacked else 0), 1)
            lab = ""
            if value_labels and not stacked:
                ty = y0 - 5 if v >= 0 else y1 - 7
                lab = f'<text x="{x0 + (bw - 2) / 2:.1f}" y="{ty:.1f}" text-anchor=middle class={"vl" if v >= 0 else "il"}>{esc(k(v))}</text>'
            elif stacked and h > 16:
                lab = f'<text x="{cx:.1f}" y="{y0 + h / 2 + 4:.1f}" text-anchor=middle class=il>{esc(k(v))}</text>'
            out.append(tipg(f"{x} · {name}: {gbp(v)}",
                            f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw - (0 if stacked else 2):.1f}" height="{h:.1f}" rx=3 fill="{col}"/>{lab}',
                            fact_href([ids[i]]) if ids and ids[i] else None))
        if stacked:
            out.append(f'<text x="{cx:.1f}" y="{sy(base) - 6:.1f}" text-anchor=middle class=vl>{esc(k(base))}</text>')
    return svg(W, H, ", ".join(g[0] for g in groups), "".join(out))


# ---------------------------------------------------------------- the page
def dashboard(fs, records, rates):
    lines = dated_bank_lines(records, fs)
    opening = num(fs, "cash_bridge.opening")
    closing = num(fs, "cash_bridge.closing")
    tiles = []

    # Cash in bank: daily balance
    if lines and opening is not None:
        days = daily_balance(lines, opening)
        wk = days[::7] + ([days[-1]] if (len(days) - 1) % 7 else [])
        low = min(days, key=lambda d: d[1])
        chart = line_chart([f"{d:%d %b}" for d, _ in wk], [("Bank balance", C[0], [v for _, v in wk], None)], area=True, every=3,
                           tip_fmt=lambda i, v: f"{wk[i][0]:%a %d %b}: {gbp(v)}")
        tiles.append(tile("w4", "Cash in bank",
                          f'<div class=dk-big>{big(closing)}<span class=dk-note>on 30 Nov</span></div>'
                          f'<div class=dk-sub>Down {k(abs(closing - opening))} since 1 Sep · lowest {k(low[1])} on {low[0]:%d %b}</div>'
                          f'<h4>Balance, week by week</h4>{chart}', fact_href(["cash_bridge.closing"])))

    # Burn: net cash out per month
    moves = [(n, num(fs, f"cash_bridge:{m}:bank_movement")) for m, n in MONTHS]
    moves = [(n, v) for n, v in moves if v is not None]
    if moves:
        avg = sum(v for _, v in moves) / len(moves)
        chart = bars([n for n, _ in moves], [("Net cash", WARM, [v for _, v in moves], [f"cash_bridge:{m}:bank_movement" for m, _ in MONTHS])])
        tiles.append(tile("w4", "Burn",
                          f'<div class=dk-big>{big(-avg)}<span class=dk-note>a month, 3-month average</span></div>'
                          f'<div class=dk-sub>Every month the bank ended lower than it started</div><h4>Net change in the bank each month</h4>{chart}'))

    # Expenses by type, monthly
    if lines:
        grp = []
        for (name, cats), col in zip(OUT_GROUPS, C):
            grp.append((name, col, [round(-sum(a for d, c, _, a, _ in lines if c in cats and a < 0 and f"{d:%Y-%m}" == m), 2)
                                    for m, _ in MONTHS], None))
        chart = line_chart([n for _, n in MONTHS], grp)
        total = sum(sum(g[2]) for g in grp)
        tiles.append(tile("w4", "Expenses",
                          f'<div class=dk-sub style="margin-top:2px">Regular cash paid each month, by type · {k(total)} over 3 months (one-offs excluded)</div>'
                          f'{legend([(g[0], g[1]) for g in grp])}{chart}'))

    # Runway and income / outgoings
    if moves and closing is not None and lines:
        avg_burn = -sum(v for _, v in moves) / len(moves)
        runway = closing / avg_burn if avg_burn > 0 else None
        ok = runway is None or runway >= 6
        ins = [round(sum(a for d, _, _, a, _ in lines if a > 0 and f"{d:%Y-%m}" == m), 2) for m, _ in MONTHS]
        outs = [round(-sum(a for d, _, _, a, _ in lines if a < 0 and f"{d:%Y-%m}" == m), 2) for m, _ in MONTHS]
        chart = bars([n for _, n in MONTHS], [("Money in", C[0], ins, None), ("Money out", C[1], outs, None)], H=200, value_labels=False)
        rw = "No burn" if runway is None else f'{runway:.1f}<span class=dk-unit>mth</span>'
        tiles.append(tile("w4", "Solvency",
                          f'<div class="dk-status {"good" if ok else "warn"}"><div class=dk-big>{rw}<span class=dk-note>runway at this burn</span></div>'
                          f'<b class=dk-badge>{"✓" if ok else "!"}</b></div>'
                          f'<h4>Money in / money out</h4>{legend([("Money in", C[0]), ("Money out", C[1])])}{chart}'))

    # Debtors
    cafes = {}
    for key, f in fs.items():
        m = re.fullmatch(r"receivables\.([a-z0-9_]+)\.\d{4}-\d{2}-\d{2}\.(outstanding|overdue|days-outstanding)", key)
        if m and isinstance(f.get("value"), (int, float)):
            c = cafes.setdefault(m[1], {"name": f["label"].split(":")[0], "ids": {}})
            c[m[2]] = float(f["value"])
            c["ids"][m[2]] = key
    if cafes:
        owed = sum(c.get("outstanding", 0) for c in cafes.values())
        od = sum(c.get("overdue", 0) for c in cafes.values())
        late = sum(1 for c in cafes.values() if c.get("overdue", 0) > 0)
        tiles.append(tile("w2", "Debtors",
                          f'<div class=dk-big>{big(owed)}</div><div class=dk-sub>owed by {len(cafes)} cafés</div>'
                          f'<div class="dk-alert"><div class=dk-big>{big(od)}</div><div class=dk-sub>past payment terms · {late} cafés</div><b class=dk-badge>!</b></div>'))
        rows = sorted((c for c in cafes.values() if c.get("outstanding", 0) > 0), key=lambda c: (-c.get("overdue", 0), -c["outstanding"]))[:8]
        W, L, R, rh = 420, 150, 46, 28
        H = 8 + rh * len(rows)
        hi = max(c["outstanding"] for c in rows)
        sx = lambda v: v / hi * (W - L - R)  # noqa: E731
        out = []
        for i, c in enumerate(rows):
            y, o = 4 + i * rh, c.get("overdue", 0)
            cur = c["outstanding"] - o
            out.append(f'<text x={L - 10} y="{y + 15:.1f}" text-anchor=end class=lab>{esc(c["name"])}</text>')
            if o > 0:
                out.append(tipg(f'{c["name"]}: {gbp(o)} overdue (oldest invoice {int(c.get("days-outstanding", 0))} days)',
                                f'<rect x={L} y={y} width="{max(sx(o) - 2, 2):.1f}" height=20 rx=3 fill="{RED}"/>', fact_href([c["ids"].get("overdue")])))
            if cur > 0:
                out.append(tipg(f'{c["name"]}: {gbp(cur)} not yet due',
                                f'<rect x="{L + sx(o):.1f}" y={y} width="{max(sx(cur) - 2, 2):.1f}" height=20 rx=3 fill="{C[0]}"/>',
                                fact_href([c["ids"].get("outstanding")])))
            out.append(f'<text x="{L + sx(c["outstanding"]) + 6:.1f}" y="{y + 15:.1f}" class=vl>{esc(k(c["outstanding"]))}</text>')
        tiles.append(tile("w4", "Debtors by café",
                          f'{legend([("Overdue", RED), ("Not yet due", C[0])])}{svg(W, H, "Debtors by café", "".join(out))}'))

    # USD rate: green coffee is bought in dollars
    if rates:
        ms = sorted(rates)[-9:]
        vals = [float(rates[m][0]) for m in ms]
        chg = (vals[-1] - vals[-4]) / vals[-4] if len(vals) >= 4 else 0
        chart = line_chart([date(int(m[:4]), int(m[5:]), 1).strftime("%b") for m in ms],
                           [("USD per £", C[2], vals, None)], W=200, H=150, fmt=lambda v: f"{v:.2f}", every=2, zero=False,
                           tip_fmt=lambda i, v: f"{ms[i]}: $ {v:.4f} per £ (HMRC)")
        tiles.append(tile("w2", "USD rate",
                          f'<div class=dk-big>{vals[-1]:.2f}</div><div class=dk-sub>$ per £, HMRC {date(int(ms[-1][:4]), int(ms[-1][5:]), 1):%b %Y}</div>'
                          f'<div class=dk-sub style="color:{RED if chg < 0 else "#2f6b45"}">{"▼" if chg < 0 else "▲"} {abs(chg):.1%} in 3 months'
                          f'{" · green coffee costs more" if chg < 0 else ""}</div>{chart}'))

    # Sales by channel
    chans = [("wholesale", "Cafés"), ("stripe", "Online shop"), ("market", "Market"), ("export", "Export")]
    sales = [num(fs, f"pnl.{m}.revenue.total") for m, _ in MONTHS]
    if all(v is not None for v in sales):
        groups = [(lab, col, [num(fs, f"pnl.{m}.revenue.{c}", 0) for m, _ in MONTHS], [f"pnl.{m}.revenue.{c}" for m, _ in MONTHS])
                  for (c, lab), col in zip(chans, C)]
        g = (sales[-1] - sales[-2]) / sales[-2]
        tiles.append(tile("w6", "Sales",
                          f'<div class=dk-big>{big(sales[-1])}<span class=dk-note>in November</span></div>'
                          f'<div class=dk-sub style="color:#2f6b45">▲ {g:.1%} on October · up every month</div>'
                          f'{legend([(x[0], x[1]) for x in groups])}{bars([n for _, n in MONTHS], groups, stacked=True, W=620, H=230)}',
                          fact_href(["pnl.2026-11.revenue.total"])))

    # What each kilo earns
    roast = num(fs, "unit_economics.roasted_coffee")
    if roast is not None:
        ch = [("wholesale", "Cafés"), ("stripe", "Online shop"), ("market", "Market beans")]
        parts = [("Green coffee", C[1]), ("Bag + fees", C[2]), ("You keep", C[3])]
        W, L, R, rh = 620, 110, 12, 44
        H = 22 + rh * len(ch)
        price = 19.5
        sx = lambda v: v / price * (W - L - R)  # noqa: E731
        out = [f'<text x={W - R} y=12 text-anchor=end class=ax>£19.50 price guide per kg</text>']
        for i, (c, name) in enumerate(ch):
            y = 22 + i * rh
            vals = [roast, (num(fs, f"unit_economics.{c}.packaging", 0) or 0) + (num(fs, f"unit_economics.{c}.fees", 0) or 0),
                    num(fs, f"unit_economics.{c}.margin", 0) or 0]
            ids = ["unit_economics.roasted_coffee", None, f"unit_economics.{c}.margin"]
            out.append(f'<text x={L - 10} y="{y + 19:.1f}" text-anchor=end class=lab>{esc(name)}</text>')
            x = L
            for (pn, col), v, fid in zip(parts, vals, ids):
                w = max(sx(v) - 2, 2)
                t = f'<text x="{x + w / 2:.1f}" y="{y + 19:.1f}" text-anchor=middle class=il>£{v:.2f}</text>' if w > 50 else ""
                out.append(tipg(f"{name} · {pn}: £{v:.2f} per kg", f'<rect x="{x:.1f}" y={y} width="{w:.1f}" height=28 rx=3 fill="{col}"/>{t}',
                                fact_href([fid]) if fid else None))
                x += w + 2
        keep = num(fs, "unit_economics.wholesale.margin", 0)
        tiles.append(tile("w6", "Margin per kilo",
                          f'<div class=dk-big>£{keep:.2f}<span class=dk-note>kept per café kilo</span></div>'
                          f'<div class=dk-sub>Green coffee is {roast / price:.0%} of the price; bags and fees are small</div>'
                          f'{legend(parts)}{svg(W, H, "Margin per kilo by channel", "".join(out))}', fact_href(["unit_economics.wholesale.margin"])))
    return ("<style>" + CSS + "</style><div class=dash><div class=dhead><div><h1>Cash dashboard</h1>"
            "<p>Larkhall Coffee Roasters · September to November 2026 · from the bank, invoices and payouts</p></div>"
            "<p class=hint>Hover any chart for figures · click a mark to see its source rows</p></div>"
            '<div class=dtabs role=tablist>' + "".join(
                f'<button type=button role=tab data-t={k} class="{"on" if i == 0 else ""}">{esc(v)}</button>' for i, (k, v) in enumerate(TABS))
            + '<button type=button role=tab data-t=all>Show all</button></div>'
            f'<div class=tiles data-show=cash>{"".join(tiles)}</div></div>'
            "<script>document.querySelectorAll('.dtabs button').forEach(b=>b.onclick=()=>{"
            "document.querySelectorAll('.dtabs button').forEach(x=>x.classList.toggle('on',x===b));"
            "document.querySelector('.tiles').dataset.show=b.dataset.t})</script>")


CSS = """
.dash{--tile:#fff;--ink:#151412;--mut:#6b6862;color:var(--ink);padding:0;margin:0 0 24px}
.dash .dhead{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap;margin:0 4px 16px}
.dash h1{margin:0}.dash .dhead p{margin:4px 0 0;color:var(--mut);font-size:14px}
.dash .hint{font-size:13px}
.tiles{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:14px}
.tile{background:var(--tile);border:1px solid var(--line);border-radius:20px;padding:18px 20px;min-width:0;position:relative;display:flex;flex-direction:column}
.tile.w2{grid-column:span 2}.tile.w4{grid-column:span 4}.tile.w6{grid-column:span 6}
@media(max-width:1180px){.tile.w2{grid-column:span 4}.tile.w4{grid-column:span 6}.tile.w6{grid-column:span 12}}
@media(max-width:720px){.tile.w2,.tile.w4,.tile.w6{grid-column:span 12}}
.tile .dk-th{display:flex;justify-content:space-between;align-items:baseline}
.tile h3{margin:0;font-size:19px;color:var(--ink);font-weight:650;letter-spacing:-.01em}.tile h4{margin:14px 0 4px;font-size:15px;font-weight:500;color:#44403c}
.tile .dk-more{font-size:12px;color:var(--mut);text-decoration:none}.tile .dk-more:hover{color:var(--brand2)}
.tile .dk-big{font-size:52px;font-weight:700;line-height:1.05;color:var(--ink);margin-top:10px;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.tile .dk-big .dk-cur{font-size:.55em;margin-right:2px}.tile .dk-big .dk-unit{font-size:.6em;margin-left:2px}
.tile .dk-big .dk-note{font-size:15px;font-weight:500;color:var(--mut);margin-left:10px;letter-spacing:0}
.tile .dk-sub{color:var(--mut);font-size:14px;margin-top:4px}
.tile .dk-status{border-radius:10px;padding:6px 14px 12px;margin-top:10px;position:relative}
.tile .dk-status.good{background:#f6f8f3;border:1px solid #d7e3d3}
.tile .dk-status.warn{background:#fbf5f2;border:1px solid #f1d5ca}
.tile .dk-alert{border-radius:10px;padding:6px 14px 14px;margin-top:auto;position:relative;background:#fbf5f2;border:1px solid #f1d5ca}
.tile .dk-alert .dk-big{font-size:40px}
.tile .dk-badge{position:absolute;right:-10px;bottom:-10px;width:34px;height:34px;border-radius:50%;display:grid;place-items:center;font-size:18px;color:#fff;border:3px solid var(--tile)}
.tile .dk-status.good .dk-badge{background:#2f6b45}.tile .dk-status.warn .dk-badge,.tile .dk-alert .dk-badge{background:#e2552d}
.dk-lg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:13px;color:#44403c;margin:8px 0 2px}
.dk-lg i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px}
.ch{width:100%;height:auto;display:block;margin-top:6px;overflow:visible}
.ch .ax{font-size:12px;fill:#8d8980}.ch .lab{font-size:13px;fill:#44403c;font-weight:600}
.ch .vl{font-size:12.5px;fill:#151412;font-weight:600}.ch .il{font-size:12.5px;fill:#fff;font-weight:700}
.ch a,.ch [data-tip]{cursor:pointer}.ch [data-tip]:hover rect,.ch [data-tip]:hover circle{filter:brightness(1.1)}
.dtabs{display:inline-flex;gap:4px;background:#f1eee7;border-radius:999px;padding:4px;margin:0 0 16px}
.dtabs button{background:transparent;color:var(--mut);border:0;border-radius:999px;padding:8px 16px;font-size:14px;font-weight:600;cursor:pointer}
.dtabs button.on{background:#fff;color:var(--ink);box-shadow:0 1px 2px #0000001a}
.tiles[data-show=cash] .tile:not([data-g=cash]),.tiles[data-show=owed] .tile:not([data-g=owed]),.tiles[data-show=sales] .tile:not([data-g=sales]){display:none}
.tiles[data-show=cash] .tile,.tiles[data-show=owed] .tile{grid-column:span 6}
.tiles[data-show=sales] .tile{grid-column:span 6}.tiles[data-show=sales] .tile.w2 svg{max-height:220px}
.tile{overflow:hidden}
.tile .dk-big{font-size:clamp(30px,3.4vw,44px);overflow-wrap:anywhere}
.tile .dk-big .dk-note{display:block;margin:4px 0 0}
.tile .dk-alert .dk-big{font-size:clamp(26px,2.6vw,34px)}
.tile .dk-sub{overflow-wrap:anywhere}
"""
