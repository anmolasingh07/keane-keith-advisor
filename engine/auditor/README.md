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

`r1`, `r2`, etc. address refs in `sources` in order. CSV headers are
normalized to lowercase underscore-separated names; PDFs expose unambiguous
labelled invoice fields (`net`, `vat`, `gross`, `date`, `currency`, `number`).
The calculator supports `+`, `-`, `*`, `/`, `abs(...)`, `pennies(...)`
(round half up), `sum(field)` across all cited rows, `count()` of cited
rows, and `iso_date(...)`. An expression can end with a Python-style
`# explanation`. No code or numerical literals from methods are executed or
used as inputs; assumptions without auditable evidence must be reviewed.

The auditor uses Close only as a location index and opens the actual
raw file/row, sheet row, or PDF page itself. It uses optional
`out/records.jsonl` only to locate sources not indexed by Close. It verifies
the calculation from the refs supplied, not whether a producer cited every
eligible row in the pack. Missing refs, unreadable sources and unrecognized
methods (including ambiguous prose) are flagged, not skipped. A GBP result
may differ by at most one penny; non-GBP results are compared exactly.
