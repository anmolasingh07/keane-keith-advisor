# Ingest status

Coordinator updates this every 15 minutes.

| # | Item | Child | PR | Tests | Rows | Note |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | stubs + runner | Claude (P2) | ingest/stubs | 7 pass | 7 / 5 / 3 | out/stubs ready for engine/ and app/ |
| 1 | bank_card | | | | | |
| 2 | stripe | | | | | |
| 3 | till | | | | | |
| 4 | sales_invoices | | | | | |
| 5 | bills | | | | | |
| 6 | payroll_loan_prices | coordinator (local) | local branch, awaiting repo access | 5 pass | 66 / 14 / 0 | final loan instalment £599.91 |
| 7 | spreadsheet | coordinator (local) | local branch, awaiting repo access | 5 pass | 0 / 10 / 0 | Cafes 942 kg vs invoices 896.67 kg/month; Sales tab sums GBP+USD |
| 8 | messages | coordinator (local) | local branch, awaiting repo access | 5 pass | 0 / 0 / 106 | Bluebell sender kept as written |
| 9 | general | | | | | |
| 10 | matcher | | | | | |

Blocked on:
- Ingest coordinator's Devin org has no push/PR access to this repo (403). No children launched yet.
- The pack is not on main (`/data/` is gitignored); children download release v1.0 `kk-larkhall.zip` into `data/pack/`.

Priority (aligned to Anmol's CONTRACT.md, 13:05): 8 messages, 6 payroll_loan_prices, 7 spreadsheet first
(the only sources CONTRACT.md says close.py does not read yet), then 1 bank_card, 4 sales_invoices, 10 matcher, then the rest.

## Anmol's changes and what ingest adapted

- 13:05: PR #2 moved engine onto `close.py` (`load_close`); Facts/Flags cite `Close.records` keys
  (sha256 of `file:locator`, 20 hex). Root CONTRACT.md: ingest records only for payroll, loan schedule,
  Cafes tab, messages. Only `engine/auditor` (PR #5) reads `out/records.jsonl`, by `id`, `source.file`,
  `source.row` and the amount fields. App branches read `out/facts.json`/`flags.json` only.
  Adapted: priority above; ingest ids stay in the `lar-` namespace so they never collide with Close keys.

- 13:25: PRs #6, #8, #12, #13, #14 merged (unit economics, forecast/scenario, monthly bridge). No CONTRACT.md change.
  close.py already indexes the workbook tabs (auditor cites `close.workbook[...]` refs), so the spreadsheet reader
  stays document-level; no per-cafe ingest records added.

## Questions for Anmol

- Should bank/Stripe/till/invoice/bill readers (items 1–5) still ship, given close.py already reads them?
  Ingest is building 6, 7, 8 first and will do 1–5 only for the source drawer unless you say otherwise.

Found while making stubs (for Anmol / engine):
- LCR-1247 is missing from the invoice sequence.
- Corner Cup's October machine rental (£114) looks unbilled.
- Maya's Cafes tab says ~942 kg/month; invoices show ~897.
- The "new invoice layout from 15 Oct" gives the same extracted text: unverified.
