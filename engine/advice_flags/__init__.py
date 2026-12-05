import re
from collections import defaultdict
from datetime import timedelta
from itertools import combinations

from close import Close, ZERO, day, money
from engine.base import Flag


def _flag(key: str, title: str, detail: str, refs: list[str]) -> Flag:
    return Flag(key=f"advice_flags.{key}", title=title, detail=detail,
                sources=list(dict.fromkeys(refs)), priority="Review", decision="pending")


def _vat(close: Close) -> Flag | None:
    vat = {row[0]: (money(row[1]), ref) for row, ref in close.workbook.get("VAT", [])
           if isinstance(row[1], (int, float))}
    estimate = vat.get("Estimated Net VAT Due / (Refund)")
    market_estimate = vat.get("Output VAT - Saturday Market")
    if estimate is None or market_estimate is None:
        return None
    output, inputs = (close.entries.get(box, []) for box in (1, 4))
    signed_close = sum((row["amount"] for row in output), ZERO) - sum(
        (row["amount"] for row in inputs), ZERO)
    market = sum((row["amount"] for row in output if row["label"].startswith("Saturday market · ")), ZERO)
    if estimate[0] == signed_close and market_estimate[0] == market:
        return None
    box_five = close.return_boxes[4]
    estimate_direction = "reclaim" if estimate[0] < 0 else "payable"
    direction = "reclaim" if signed_close < 0 else "payable"
    refs = [estimate[1], market_estimate[1], *(ref for row in output + inputs for ref in row["refs"])]
    return _flag(
        "vat-estimate", "Maya's VAT estimate differs from the draft return",
        f"The workbook estimates £{abs(estimate[0]):,.2f} {estimate_direction} with "
        f"£{market_estimate[0]:,.2f} of market output VAT. Close includes £{market:,.2f} of "
        f"Saturday market output VAT and shows £{box_five:,.2f} {direction} in Box 5. "
        "Fiona, can you confirm the market hot-drink VAT treatment before sharing the draft?", refs,
    )


def _stripe(close: Close) -> Flag | None:
    start = close.end - timedelta(days=3)
    bank_dates = {ref: when for when, _, _, ref in close.bank}
    posted = {row["refs"][0] for row in close.entries.get(6, [])}
    payouts = {row["balance_transaction_id"]: (payout, ref)
               for payout in close.payouts for row, ref in payout["rows"]}
    groups = defaultdict(list)
    for ident, (row, ref) in close.activity.items():
        if ref not in posted or row["reporting_category"] != "charge" or not start <= day(row["created"]) <= close.end:
            continue
        payout, payout_ref = payouts.get(ident, (None, None))
        bank_ref = payout["bank"] if payout else None
        if bank_ref:
            when, timing = bank_dates[bank_ref], "bank credit"
        elif payout:
            when, timing = payout["date"], "payout report; bank credit not confirmed"
        elif row.get("available_on"):
            try:
                when = day(row["available_on"])
            except (TypeError, ValueError):
                continue
            timing = "available for payout; bank credit not confirmed"
        else:
            continue
        if when > close.end:
            groups[when, timing].append((row, [r for r in (ref, payout_ref, bank_ref) if r]))
    if not groups:
        return None
    detail, refs = [], []
    for (when, timing), rows in sorted(groups.items()):
        gross = sum((money(row["gross"]) for row, _ in rows), ZERO)
        net = sum((money(row["net"]) for row, _ in rows), ZERO)
        detail.append(f"£{gross:,.2f} in charges (£{net:,.2f} after fees) dated {start:%d %b}"
                      f"–{close.end:%d %b}: {when:%d %b %Y} ({timing}).")
        refs.extend(ref for _, sources in rows for ref in sources)
    return _flag(
        "stripe-cutoff", "Quarter-end Stripe sales and December cash timing",
        " ".join(detail) + " Fiona, can you confirm the settlement date for the cash bridge?", refs,
    )


def _invoice_refs(close: Close) -> dict[str, str]:
    return {match[1].upper(): ref for ref, (file, locator, _) in close.records.items()
            if (match := re.search(r"/sales-invoices/(LCR-\d+)\.pdf$", file, re.I))
            and locator in {"", "page 1"}}


def _sequence(invoices: dict[str, str]) -> Flag | None:
    before, missing, after = "LCR-1246", "LCR-1247", "LCR-1248"
    if missing in invoices or before not in invoices or after not in invoices:
        return None
    return _flag(
        "missing-lcr-1247", "Invoice LCR-1247 missing from the sales invoice sequence",
        f"The available invoice files jump from {before} to {after}. "
        f"Maya, what happened to {missing}?", [invoices[before], invoices[after]],
    )


def _overdue(close: Close, invoices: dict[str, str]) -> list[Flag]:
    cafes = {row[0]: (row[3], ref) for row, ref in close.workbook.get("Cafes", [])
             if isinstance(row[3], int)}
    balances = defaultdict(dict)
    for row, ref in close.workbook.get("Sales", []):
        ident, invoice_date, cafe, currency, _, _, gross, *_ = row
        if cafe not in cafes or currency != "GBP" or ident not in invoices:
            continue
        issued = day(invoice_date)
        if close.start <= issued <= close.end:
            balances[cafe][ident] = (issued, money(gross), ref)

    credits = [(when, label.upper(), amount, ref) for when, label, amount, ref in close.bank
               if close.start <= when <= close.end and amount > 0]
    statement_ends = {}
    for when, _, _, ref in sorted(close.bank, key=lambda line: line[0]):
        if close.start <= when <= close.end:
            statement_ends[close.records[ref][0]] = ref
    results = []
    for cafe, sales in sorted(balances.items()):
        terms, terms_ref = cafes[cafe]
        open_items = {}
        for ident, (issued, gross, ref) in sales.items():
            matched = [(amount, bank_ref) for when, label, amount, bank_ref in credits
                       if when >= issued and re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w-])", label)]
            balance = gross - sum((amount for amount, _ in matched), ZERO)
            if balance > 0:
                open_items[ident] = (issued, balance, ref, [bank_ref for _, bank_ref in matched])
        for when, label, amount, _ in credits:
            if label != f"{cafe.upper()} REMITTANCE":
                continue
            eligible = [ident for ident, (issued, _, _, _) in open_items.items() if issued <= when]
            allocations = (ids for count in range(1, len(eligible) + 1) for ids in combinations(eligible, count)
                           if sum((open_items[ident][1] for ident in ids), ZERO) == amount)
            allocation = next(allocations, None)
            if allocation and next(allocations, None) is None:
                for ident in allocation:
                    del open_items[ident]
        lines, refs = [], [terms_ref]
        for ident, (issued, balance, ref, matched) in sorted(open_items.items()):
            due = issued + timedelta(days=terms)
            if due >= close.end:
                continue
            lines.append(f"{ident}: £{balance:,.2f} unmatched, due {due:%d %b %Y}")
            refs.extend([ref, invoices[ident], *matched])
        if lines:
            key = re.sub(r"[^a-z0-9]+", "-", cafe.lower()).strip("-")
            results.append(_flag(
                f"overdue-{key}", f"Overdue café invoices to confirm: {cafe}",
                f"As of {close.end:%d %b %Y}, on {terms}-day workbook terms, the available bank credits "
                f"do not fully cover: {'; '.join(lines)}. Maya, can you confirm the outstanding balance?",
                refs + list(statement_ends.values()),
            ))
    return results


def build_flags(close: Close) -> list[Flag]:
    if close.period != "open":
        return []
    invoices = _invoice_refs(close)
    flags = [flag for flag in (_vat(close), _stripe(close), _sequence(invoices)) if flag is not None]
    return flags + _overdue(close, invoices)
