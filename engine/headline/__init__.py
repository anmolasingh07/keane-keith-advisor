"""Write the briefing summary from the engine's published Facts and Flags."""

import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from engine.base import ROOT


BLUEBELL_CORRECTION_FLAG = "advice_flags.bluebell-bci-5512-vat"
BANK_CONTROLS = {"bank_movement", "opening", "closing", "bank_line_sum", "bank_reconciliation"}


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


def _total(rows):
    return sum((Decimal(str(row["value"])) for row in rows), Decimal(0))


def _bridge_line(key, label, value, rows):
    return {
        "key": key,
        "label": label,
        "value": float(value),
        "unit": "GBP",
        "fact_ids": [row["id"] for row in rows],
        "sources": list(dict.fromkeys(ref for row in rows for ref in row["sources"])),
    }


def _pounds(value, *, signed=False):
    sign = "−" if value < 0 else "+" if signed else ""
    return f"{sign}£{abs(value):,.2f}"


def _profit_to_cash(facts, bank_movement):
    if bank_movement is None:
        return [], None
    start, end = bank_movement["period"].split("/")
    groups = defaultdict(list)
    for fact in facts:
        parts = fact["id"].split(":")
        if len(parts) != 3 or parts[0] != "cash_bridge":
            continue
        _, period, key = parts
        if start <= period <= end and key not in BANK_CONTROLS and fact["unit"] == "GBP":
            groups[key].append(fact)
    profit_rows = groups.pop("operating_profit", [])
    if not profit_rows:
        return [], None
    profit = _total(profit_rows)
    adjustments = {key: _total(rows) for key, rows in groups.items()}
    largest = sorted((key for key in adjustments if adjustments[key] < 0),
                     key=lambda key: (adjustments[key], key))[:3]
    other_rows = [row for key, rows in groups.items() if key not in largest for row in rows]
    other = _total(other_rows)
    bank_change = _total([bank_movement])
    if profit + sum((adjustments[key] for key in largest), other) != bank_change:
        raise ValueError("Headline profit-to-cash bridge does not reconcile to the bank movement")

    causes = [_bridge_line(key, groups[key][0]["label"], adjustments[key], groups[key]) for key in largest]
    lines = [
        _bridge_line("operating_profit", profit_rows[0]["label"], profit, profit_rows),
        *causes,
        _bridge_line("other_timing", "Other timing", other, other_rows),
        _bridge_line("bank_change", bank_movement["label"], bank_change, [bank_movement]),
    ]
    timing = [f"{groups[key][0]['label'].lower()} ({_pounds(adjustments[key], signed=True)})" for key in largest]
    timing.append(f"other timing ({_pounds(other, signed=True)})")
    timing_text = " and ".join(filter(None, (", ".join(timing[:-1]), timing[-1])))
    change = (f"the bank balance {'fell' if bank_change < 0 else 'rose'} by £{abs(bank_change):,.2f}"
              if bank_change else "the bank balance did not change")
    sentence = f"Estimated operating profit was {_pounds(profit)}; after {timing_text}, {change}."
    return lines, sentence


def build_headline(facts, flags):
    by_id = {fact["id"]: fact for fact in facts}

    def cited(fact_id):
        return _cited_fact(by_id.get(fact_id))

    bridge_lines, bridge_sentence = _profit_to_cash(facts, by_id.get("cash_bridge.movement"))
    gaps = {case: cited(f"scenario.{case}.extra_working_capital") for case in ("baseline", "steamline")}
    missing_gaps = [case for case, gap in gaps.items() if gap is None]
    return {
        "bank_fall": {
            "opening_balance": cited("cash_bridge.opening"),
            "closing_balance": cited("cash_bridge.closing"),
            "change": cited("cash_bridge.movement"),
        },
        "cash_bridge_causes": bridge_lines,
        "cash_bridge_sentence": bridge_sentence,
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
