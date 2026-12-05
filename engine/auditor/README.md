# Fact auditor

From the repository root, after installing the requirements and extracting the
data pack per the root README:

```sh
python -m engine.auditor
```

The CLI reads `out/facts.json` (or `out/stubs/facts.json` when the main file
is absent), replaces only auditor-owned entries in `out/flags.json`, and leaves
the fact input untouched. It exits 0 for a clean audit, 1 for flagged facts,
and 2 for invalid or unavailable inputs. Use `--data` or `--out` to override
the directories.

## Recomputable methods

The engine contract does not prescribe a `method` grammar. Producers can use
these methods without changing the Fact schema:

| Method | Source refs |
| --- | --- |
| `bank.month_end_balance` | One ref to the final row of the month’s bank export; `period` must be `YYYY-MM`. |
| `calc: sum(bank_amount)` | Bank CSV rows; the auditor computes credit minus debit from each cited row. |
| `calc: sum(gross)` | CSV rows with a `gross` field, such as already selected Stripe activity rows. |
| `calc: pennies(r1.net / r2.usd_per_gbp)` | A PDF invoice page and the matching monthly exchange rate CSV row. |
| `calc: r1.C` | Column C of the cited Excel worksheet row. |
| `days: 2026-11-30 - r3.date` | The third cited ref must have an invoice date; the result is an exact whole number of days. |
| `assumption: r1.price_per_kg` | Raw evidence declaring the input, e.g. a JSON object referenced by an ingest record; the declaration must match exactly. |
| `calc: market_net(r1, r2, r3)` | One market day's TillPoint item rows and, if present, its cash-deposit bank row or Market workbook row. |

`r1`, `r2`, etc. address refs in `sources` in order. CSV headers are
normalized to lowercase underscore-separated names; PDFs expose unambiguous
labelled invoice fields (`net`, `vat`, `gross`, `date`, `currency`, `number`).
The calculator supports `+`, `-`, `*`, `/`, `abs(x)`, `min(x, ...)`,
`max(x, ...)`, `pennies(x)` (round half up), `ceil_penny(x)`,
`sum(field)` across all cited rows, `count()` of cited rows, `positive(x)`
(floor at zero), `zero()`, and `remaining(x)` (one minus a fraction).
`market_net(...)` apportions cash using the card hot-drinks share, rounds
that share to pence, and subtracts one sixth of gross hot-drinks sales
rounded to pence. Use one call per market day in totals, e.g.
`calc: market_net(r1, r2) + market_net(r3, r4) - r5.bank_amount`.

### Scenario inputs and derived results

| Purpose | Example method |
| --- | --- |
| Declared model input | `assumption: r1.roast_loss`. The raw file must declare that value explicitly. A buyer email requesting a quote does not declare the modeled price. |
| Observed offer volume or terms | `calc: r1.offer_kg` or `calc: r1.offer_terms` on the Steamline email. |
| Launch in the first applicable year | `calc: next_annual(r1.offer_launch, date("2026-12-01"))` on the buyer email. |
| Green coffee and bag prices | `calc: r1.green_price` on the USD invoice, or `calc: r1.bag_price / r1.bag_size` on the packaging invoice. |
| Supplier delay | `calc: days_between(r1.due_date, r1.date)` on the supplier invoice. |
| First receipt | `calc: add_days(fact("scenario.assumption.launch"), fact("scenario.assumption.customer_terms"))`. |
| Minimum closing balance or its first date | `calc: cash_min(fact("scenario.opening"), date("2026-12-01"), date("2027-03-01"), flow(fact("payment.date"), -fact("payment.amount")))`; use the same arguments with `cash_min_date` for the date. Supply every relevant dated flow. |
| Positive receipts, positive outflows, or closing balance | `calc: cash_in(date("2026-12-01"), date("2026-12-07"), flow(r1.date, r1.gross))`; `cash_out(start, end, ...)` sums the magnitude of negative flows. `cash_delta(opening, start, end, ...)` adds signed flows to opening. Windows are inclusive; same-day changes count together for daily closing balances. |
| Peak draw or funding gap | `calc: positive(-fact("scenario.steamline.lowest_balance"))`; for peak draw compute the minimum of incremental flows with opening `zero()`. For extra working capital, subtract baseline gap and floor the result with `positive(...)`. |
| Break-even price | `calc: ceil_penny(fact("scenario.direct_cost") / fact("scenario.delivered_kg"))`. The referenced numerator and denominator must themselves audit. Use `month_weekday_count(date(...))` for batches per month on the given date's weekday. |

`iso_date(r1.created)` reads the calendar date of a source timestamp without
changing its time zone. `fact("id")` uses an independently verified result
from the same facts array; list that dependency's raw refs in the calling
Fact's `sources` too. Derived scenario outputs require replayable schedules
expressed as dated flows and verified inputs, not prose or the reported
forecast output as its own evidence. An expression can end with a
Python-style `# explanation`. The auditor never executes method strings as
code or accepts arbitrary numeric literals as calculated results.

The auditor uses Close only as a location index and opens the actual
raw file/row, sheet row, or PDF page itself. It uses optional
`out/records.jsonl` only to locate sources not indexed by Close. It verifies
the calculation from the refs supplied, not whether a producer cited every
eligible row in the pack. Missing refs, unreadable sources and unrecognized
methods (including ambiguous prose) are flagged, not skipped. A GBP result
may differ by at most one penny; non-GBP results are compared exactly.
