"""Terminal demo: python cli.py [why|changed|steamline] [--price 17.5] [--terms 30] [--kg 1400] [--fx 10]"""
import argparse

from cfo.insights import Advisor
from cfo.model import Book, Model
from cfo.narrator import polish, render

p = argparse.ArgumentParser()
p.add_argument("question", nargs="?", default="changed", choices=["why", "changed", "steamline", "findings"])
p.add_argument("--price", type=float)
p.add_argument("--terms", type=int, default=60)
p.add_argument("--kg", type=float, default=1400)
p.add_argument("--fx", type=float, default=0, help="dollar rise in percent")
a = p.parse_args()

adv = Advisor(Model(Book.load()))
if a.question == "findings":
    for f in adv.fiona_queue():
        print(f"[{f['severity'].upper()}] for {f['for']}: {f['title']}\n  {f['detail']}\n  -> {f['action']}\n")
    raise SystemExit
advice = {"why": adv.why_bank_down, "changed": adv.what_changed,
          "steamline": lambda: adv.steamline(price=a.price, terms=a.terms, kg_month=a.kg, fx_shock=a.fx / 100)}[a.question]()
text, report = polish(render(advice))
print(text)
print("\n--- sources ---")
for l in advice.lines:
    ev = l.evidence[0] if l.evidence else None
    where = f"{ev['file']} " + (f"row {ev['row']}" if 'row' in ev else f"p{ev.get('page')}:{ev.get('line')}" if 'page' in ev else "") if ev else "computed"
    print(f"  {l.fact or '-':28} {where}")
print(f"\n[narrator] {'Claude' if report['used_model'] else 'template'}: {report.get('reason', '')}")
