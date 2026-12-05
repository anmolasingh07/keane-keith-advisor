# Larkhall monthly cash bridge

`engine.cash_bridge.run()` returns the existing quarterly bank groups and
quarterly movement; the engine runner also includes the monthly bridge.

`engine.cash_bridge.build_bridge()` returns a `Bridge` with `facts`, `flags` and
`records`. Pass the facts and flags to the shared `engine.base.write_outputs`
alongside the other modules' results. Use `Bridge.records` to resolve bridge
sources: it holds the original Close keys from both quarters and an evidence
ref for the Alderway schedule PDF created with `Close.source` on a private
snapshot. Neither cached Close is modified.

The Bank section is a statement control, not a profit estimate. Each signed
bank movement has its own fact. Row checks follow source order for movements
on the same day. The monthly control compares their sum with the difference
between the previous and current statement closing balances, including
August's final row as September's opening.

The profit-to-cash section starts with an evidenced operating profit proxy,
before interest. It uses Close's net sales and supported costs (not a full
expense ledger), workbook gross wages, and bank-evidenced account fees and
market pitch costs. The evidenced industrial grinder is treated as capital
equipment rather than operating expense; depreciation is not modelled. Green
coffee purchases are treated as expenses for this proxy; no stock value or
consumption is inferred from purchase invoices.
Creditor, card and platform changes are coverage-sensitive timing estimates,
not closing balance assertions. Positive adjustments increase cash. FX from
matched USD settlements is separated from stated fees; VAT cash excludes PAYE.
The evidenced stall change float is a transfer, not an expense. Unsupported
movements remain explicit rather than being allocated to profit or working
capital.

Methods follow the auditor's expression grammar wherever it exposes the
necessary inputs. The current auditor cannot recompute the market VAT and
fee routine used by profit, tax accrual and settlement; extract embedded
fees from statement text for FX and transfer fees; read principal and
interest from the loan schedule; or verify a stock-evidence status or an
empty set of VAT payments. Those facts describe the actual method rather
than use an expression that does not prove the amount.

Run `python -m unittest engine.cash_bridge.test_cash_bridge engine.cash_bridge.test_monthly`
after extracting the release pack as described in the root README.
