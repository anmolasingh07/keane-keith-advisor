"""Write the briefing summary from the engine's published Facts and Flags."""

import json
import re
from pathlib import Path

from engine.base import ROOT


BLUEBELL_CORRECTION_FLAG = "advice_flags.bluebell-bci-5512-vat"


def _cited_fact(fact):
    if fact is None:
        return None
    return {"fact_id": fact["id"], **{key: fact[key] for key in ("label", "value", "unit", "sources")}}


def _fiona_flags(flags):
    ranked = []
    for flag in flags:
        if flag["key"] == BLUEBELL_CORRECTION_FLAG:
            rank = 0
        elif flag["decision"] != "pending":
            continue
        elif flag["priority"] == "Hold":
            rank = 1
        elif re.search(r"\bFiona\b", flag["detail"], re.IGNORECASE):
            rank = 2
        else:
            continue
        ranked.append((rank, flag["title"], flag["key"], flag))
    ranked.sort(key=lambda entry: entry[:3])
    return [entry[3] for entry in ranked[:3]]


def build_headline(facts, flags):
    by_id = {fact["id"]: fact for fact in facts}

    def cited(fact_id):
        return _cited_fact(by_id.get(fact_id))

    outflows = [
        fact for fact in facts
        if fact["id"].startswith(("cash_bridge.payments.", "cash_bridge.one-offs."))
        and fact["value"] < 0
    ]
    largest_causes = sorted(outflows, key=lambda fact: (fact["value"], fact["id"]))[:3]
    gaps = {case: cited(f"scenario.{case}.extra_working_capital") for case in ("baseline", "steamline")}
    missing_gaps = [case for case, gap in gaps.items() if gap is None]
    return {
        "bank_fall": {
            "opening_balance": cited("cash_bridge.opening"),
            "closing_balance": cited("cash_bridge.closing"),
            "change": cited("cash_bridge.movement"),
        },
        "cash_bridge_causes": [_cited_fact(fact) for fact in largest_causes],
        "steamline": {
            "lowest_balance": cited("scenario.steamline.lowest_balance"),
            "lowest_date": cited("scenario.steamline.lowest_date"),
        },
        "working_capital_gap": gaps,
        "break_even_price": cited("scenario.break_even_price"),
        "top_flags": _fiona_flags(flags),
        "notes": (
            ["Scenario buffer gap fact not available for: " + ", ".join(missing_gaps) + "."]
            if missing_gaps else []
        ),
    }


def write_headline(*, out=ROOT / "out"):
    folder = Path(out)
    facts = json.loads((folder / "facts.json").read_text(encoding="utf-8"))
    flags = json.loads((folder / "flags.json").read_text(encoding="utf-8"))
    headline = build_headline(facts, flags)
    (folder / "headline.json").write_text(
        json.dumps(headline, allow_nan=False, indent=2) + "\n", encoding="utf-8")
