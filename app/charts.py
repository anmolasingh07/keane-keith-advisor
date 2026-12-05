"""Charts for the Steamline page and shared helpers for the dashboard: inline SVG, no libraries, every mark links to its fact.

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


# ---------------------------------------------------------------- Steamline: forecast lines
def forecast(live, buffer, name="Steamline"):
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
                        None, f"Week of {(start + timedelta(days=7 * i)):%d %b}: with {name} {gbp(s)} · without {gbp(b)}")
                   for i, (b, s) in enumerate(zip(base, with_)))
    k = min(range(n), key=lambda i: with_[i])
    labels = (f'<text x={W - R + 8} y="{sy(base[-1]) + 4:.1f}" class=lab style="fill:{MUTED}">Without {gbp(base[-1], short=True)}</text>'
              f'<text x={W - R + 8} y="{sy(with_[-1]) + 4:.1f}" class=lab style="fill:{SERIES[0]}">With {gbp(with_[-1], short=True)}</text>'
              f'<text x="{sx(k):.1f}" y="{sy(with_[k]) + 22:.1f}" text-anchor=middle class=call style="fill:{BAD}">Lowest week {gbp(with_[k], short=True)}</text>')
    dash = 'stroke-dasharray="6 4"'
    svg = (f'<svg class=viz viewBox="0 0 {W} {H}" role=img aria-label="13-week bank forecast with and without {esc(name)}">'
           f'{grid}{zone}<path d="{gapfill}" fill="{SERIES[0]}" opacity=.12 />{line(base, OTHER, 2, dash)}'
           f'{line(with_, SERIES[0], 2.6)}{dots}{xs}{labels}</svg>')
    return ('<div class="card chapter"><div class=eyebrow>13-week forecast</div><h2>Where the bank goes, week by week</h2>'
            '<p class=lead>The shaded wedge is the cash the deal ties up: you buy and roast beans weeks before ' f'{esc(name)} pays. '
            'Red dots are weeks below the safety buffer.</p>'
            f'{svg}{legend([(f"With {name}", SERIES[0]), (f"Without {name}", OTHER), ("Cash tied up by the deal", "#e9d7cc"), ("Below safety buffer", BAD)])}</div>')


def terms_sensitivity(rows, current_days, name="Steamline"):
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
    return card("Negotiate the terms", f"How fast {name} pays decides whether you need funding",
                "Same volume and price; only the payment terms change. Each row is a full engine rerun. Bold is the current setting.", svg)


CSS = """
.rec{padding:26px 28px;border-width:2px}.rec.t-good{border-color:#bfe0cb}.rec.t-warn{border-color:#f1d9a4}.rec.t-bad{border-color:#f0c4b4}
.ico{width:26px;height:26px;flex:none}.ico circle{fill:var(--good)}.ico.warn circle{fill:#d99a1e}.ico.bad circle{fill:var(--bad)}.ico.info circle{fill:#8a7f76}
.rec-top{display:flex;gap:16px;align-items:flex-start}.rec-top .ico{width:46px;height:46px}
.rec-badge{display:inline-block;font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;padding:3px 10px;border-radius:999px}
.rec.t-good .rec-badge{background:var(--goodbg);color:var(--good)}.rec.t-warn .rec-badge{background:var(--warnbg);color:var(--warn)}.rec.t-bad .rec-badge{background:var(--badbg);color:var(--bad)}
.rec-head{font-size:21px;font-weight:600;line-height:1.4;margin:8px 0 0;letter-spacing:-.01em;max-width:62ch}
.rec-viz{display:grid;grid-template-columns:1fr 1fr;gap:28px;margin:24px 0 8px;padding-top:20px;border-top:1px solid var(--line)}
@media(max-width:760px){.rec-viz{grid-template-columns:1fr}}
.viz-t{font-size:12px;letter-spacing:.07em;text-transform:uppercase;color:var(--muted);font-weight:600;margin-bottom:12px}
.mbar{display:flex;height:26px;border-radius:9px;overflow:hidden;background:#f1ece6}.mbar i{display:block;height:100%}
i.c{background:#c9b8a6}i.m{background:#3f9a68}i.zr{background:#e9a48d}i.za{background:#f3d38c}i.zg{background:#a9d6b8}
.mleg{display:flex;flex-wrap:wrap;gap:4px 18px;margin-top:9px;font-size:13.5px;color:#44403c}
.mleg i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.rec .muted{font-size:13px;margin:8px 0 0}
.gauge{position:relative;padding:46px 0 30px}.gauge .track{position:relative;height:14px;border-radius:999px;overflow:visible;background:#f1ece6}
.gauge .track>i{position:absolute;top:0;bottom:0}.gauge .zr{left:0;border-radius:999px 0 0 999px}.gauge .zg{border-radius:0 999px 999px 0}
.gauge .dot{width:20px;height:20px;border-radius:50%;top:-3px!important;bottom:auto!important;transform:translateX(-50%);border:3px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.3)}
.gauge .dot.t-good{background:var(--good)}.gauge .dot.t-warn{background:#d99a1e}.gauge .dot.t-bad{background:var(--bad)}
.gauge .dot.ring{background:#fff;border:3px solid #78716c;box-shadow:none}
.gauge .tick{width:2px;top:-6px!important;bottom:-6px!important;background:#57534e}
.gauge .mk{position:absolute;top:0;transform:translateX(-50%);font-size:12px;color:var(--muted);text-align:center;line-height:1.2;white-space:nowrap}
.gauge .mk b{display:block;font-size:15px;color:var(--ink)}.gauge .mk.with b{font-size:17px}.gauge .mk.t-bad b{color:var(--bad)}.gauge .mk.t-warn b{color:var(--warn)}
.gauge .mk.without{top:4px;opacity:.8}.gauge .mk.with{z-index:1}
.gauge .cush{position:absolute;bottom:0;transform:translateX(-50%);font-size:12px;color:#57534e;white-space:nowrap}
.rec-steps{margin-top:22px;padding-top:20px;border-top:1px solid var(--line);display:grid;gap:10px}
.step{display:flex;gap:14px;align-items:center;padding:13px 16px;border:1px solid var(--line);border-radius:14px;background:#fff;color:inherit;
  text-decoration:none;text-align:left;font:inherit;width:100%;cursor:default}
a.step,button.step{cursor:pointer}a.step:hover,button.step:hover{border-color:var(--brand2);background:#fdfbf8;filter:none}
.step div{flex:1}.step b{display:block;font-size:15.5px}.step span{font-size:13.5px;color:var(--muted)}.step em{font-style:normal;font-weight:600;color:var(--brand);font-size:13.5px;white-space:nowrap}
button.step.ask{background:#faf6f1;border-style:dashed}
.tag{display:inline-block;font-size:12px;font-weight:700;padding:2px 9px;border-radius:999px;white-space:nowrap}
.tag.good{background:var(--goodbg);color:var(--good)}.tag.warn{background:var(--warnbg);color:var(--warn)}.tag.bad{background:var(--badbg);color:var(--bad)}
.voltab small{display:block;font-size:12px;color:var(--muted)}.voltab td small{margin-top:2px}.voltab .vbar.m i{background:#3f9a68}.voltab .vbar.neg i{background:var(--bad)}
.voltab .ok{color:var(--good);font-weight:600}
.chat-pill{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px}.chat-pill small{color:var(--muted);font-size:12px}
.msg details.part{margin:6px 0 0;border-top:1px solid var(--line);padding-top:6px}.msg details.part summary{cursor:pointer;list-style:none}
.msg details.part summary::after{content:" +";color:var(--muted)}.msg details[open].part summary::after{content:" −"}
.msg .part.fiona{background:#f4efe8;border-radius:10px;padding:8px 10px;margin-top:8px}
.voltab td{vertical-align:middle;font-variant-numeric:tabular-nums} .voltab tr.on td{background:#faf6f1}
.vbar{display:inline-block;width:120px;height:10px;border-radius:999px;background:#f1ece6;margin-right:8px;vertical-align:middle;overflow:hidden}
.vbar i{display:block;height:100%;background:#e3a58f;border-radius:999px}
.advisor{position:fixed;right:22px;bottom:22px;z-index:40;font-size:14.5px}
.adv-toggle[hidden]{display:none}
.adv-toggle{box-shadow:0 8px 24px rgba(0,0,0,.18);padding:13px 20px;font-size:15px}
.adv-panel{width:min(440px,calc(100vw - 32px));max-height:min(640px,calc(100vh - 110px));display:flex;flex-direction:column;
  background:#fff;border:1px solid var(--line);border-radius:20px;box-shadow:0 18px 50px rgba(0,0,0,.18);overflow:hidden}
.adv-panel[hidden]{display:none}
.adv-head{display:flex;justify-content:space-between;gap:10px;padding:14px 16px;border-bottom:1px solid var(--line)}
.adv-head .muted{font-size:12px;margin-top:2px} .adv-close{padding:4px 12px;font-size:18px;line-height:1;height:32px}
.adv-log{flex:1;overflow:auto;padding:14px 16px;display:flex;flex-direction:column;gap:10px;min-height:120px}
.msg{padding:10px 13px;border-radius:14px;max-width:100%} .msg.me{align-self:flex-end;background:var(--ink);color:#fff;max-width:85%}
.msg.bot{background:#faf8f4;border:1px solid var(--line)} .msg .answer{margin:0;padding:0;background:none;border:0;font-size:14px}
.msg .answer .big{font-size:15px} .msg .asked{margin:0 0 6px;font-size:12px}
.adv-chips{display:flex;flex-wrap:wrap;gap:6px;padding:0 16px 8px}
.chip{background:#fff;color:var(--ink);border:1px solid var(--line);padding:5px 11px;font-size:12.5px;font-weight:500}
.chip:hover{border-color:var(--brand2);filter:none}
.adv-ctx{display:block;padding:0 16px 8px;font-size:12px} .adv-form{padding:0 16px 16px} .adv-form input{min-width:0}
.chapter h2{margin:6px 0 4px;font-size:22px;letter-spacing:-.01em}
.chapter .lead{color:var(--muted);margin:0 0 14px;max-width:70ch}
.viz{width:100%;height:auto;display:block;overflow:visible;font-family:inherit}
.viz .ax{font-size:12px;fill:#78716c}.viz .lab{font-size:13px;fill:#1c1917;font-weight:600}
.viz .call{font-size:12px;fill:#44403c;font-weight:600}.viz .in{font-size:12px;fill:#fff;font-weight:600}.viz .in.dark{fill:#1c1917}
.viz a,.viz [data-tip]{cursor:pointer}.viz a:hover rect,.viz a:hover circle{filter:brightness(1.12)}
.vlegend{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:10px;font-size:13px;color:#57534e}
.vlegend i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.spark{display:block;width:100%;max-width:140px;height:34px;margin-top:8px}
.mini{display:block;width:100%;height:auto;margin-top:12px;overflow:visible}
.mini .mv{font-size:10.5px;font-weight:700;fill:#44403c}.mini .ml{font-size:10px;fill:#78716c}.mini .mg{font-size:10.5px;font-weight:700}
.vtip{position:fixed;pointer-events:none;background:#1c1917;color:#fff;font-size:13px;padding:7px 10px;border-radius:7px;
  box-shadow:0 6px 20px rgba(0,0,0,.18);z-index:50;max-width:320px;opacity:0;transition:opacity .08s}
.chapnav{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 18px}
.chapnav a{font-size:13px;padding:6px 12px;border-radius:999px;background:#fff;border:1px solid var(--line);color:var(--ink);text-decoration:none}
.chapnav a:hover{border-color:var(--brand2)}
@media (max-width:640px){.viz .ax,.viz .call,.viz .in{font-size:15px}.viz .lab{font-size:16px}}
@media (prefers-reduced-motion:reduce){.vtip{transition:none}}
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


