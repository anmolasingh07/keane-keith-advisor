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
| 6 | payroll_loan_prices | | | | | |
| 7 | spreadsheet | | | | | |
| 8 | messages | | | | | |
| 9 | general | | | | | |
| 10 | matcher | | | | | |

Blocked on: the pack in `data/pack/` on main (tests skip until it is there, or set `KK_PACK`).

Found while making stubs (for Anmol / engine):
- LCR-1247 is missing from the invoice sequence.
- Corner Cup's October machine rental (£114) looks unbilled.
- Maya's Cafes tab says ~942 kg/month; invoices show ~897.
- The "new invoice layout from 15 Oct" gives the same extracted text: unverified.
