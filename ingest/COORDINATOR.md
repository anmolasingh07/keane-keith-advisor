# Ingest coordinator brief (Person 2)

Paste the prompt below into the coordinator Devin. Everything after it is the per-item brief the
coordinator hands to each child, with quirks already found in the Larkhall files.

## Prompt for the coordinator Devin

> Read CONTRACT.md, AGENTS.md and ingest/COORDINATOR.md. You coordinate ingest/. The stub files in
> out/stubs/ and the runner ingest/run.py are already on branch ingest/stubs: merge that PR first.
> Then spin up one managed Devin per item below, 40 minute ACU limit each, working only in
> ingest/<item>/, reading data/pack/clients/larkhall as the files come, writing exactly to the
> contract with source file and row on every record, with a pytest on the real files.
> Each child gives the brief for its item from ingest/COORDINATOR.md. One PR each; merge green PRs
> yourself, then run `python ingest/run.py` on main and paste its counts into ingest/STATUS.md.
> Message me only if a child is blocked or a test fails twice.
> Items: 1 bank_card, 2 stripe, 3 till, 4 sales_invoices, 5 bills, 6 payroll_loan_prices,
> 7 spreadsheet, 8 messages, 9 general, 10 matcher.

## Rules every child follows

- Folder: `ingest/<item>/` only. Files: `read.py`, `test_read.py`, optional `README.md`.
- Interface (the runner imports it; never write to `out/` yourself):

  ```python
  def read(pack: pathlib.Path, client: str = "larkhall") -> dict:
      return {"records": [...], "documents": [...], "messages": [...]}  # any key may be missing
  ```
  Only the matcher (item 10) also exposes `link(combined) -> combined`.
- Every row validates against `data/pack/schema/{transaction,document,message}.schema.json`
  (`additionalProperties: false`, so no extra keys). See `out/stubs/*.jsonl` for one real example of each.
- Every row cites its source: records `{file, row}` (CSV, header = row 1) or `{file, page, line}` (PDF);
  documents `{file, pages}`; messages `{file, line}` or `{file, message_id}`. Paths are relative to the pack.
- Values are read by code from the file, never typed. Money as float rounded to 2 dp; dates ISO.
- Ids are stable and unique across all items (the runner rejects duplicates):

  | Item | Id pattern |
  | --- | --- |
  | bank | `lar-bank-YYYYMM-RRRR` (row, header = 1) |
  | card | `lar-card-YYYYMM-PPLL` (page, line) |
  | stripe | `lar-stripe-<balance_transaction_id>` |
  | till | `lar-till-<Transaction ID>-<row>` |
  | documents | `lar-doc-<number>`; remittances `lar-doc-remit-<payer-slug>-<date>`; others `lar-doc-<kind>-<slug>` |
  | messages | `lar-msg-email-YYYYMMDD-HHMM`, `lar-msg-wa-YYYYMMDD-HHMMSS` (timestamp, not line: this-week/ re-exports the chat) |
- Test: `pytest ingest/<item>` on the real files, with at least one total checked against a figure in the file itself
  (a statement closing balance, a payout total, a document total).
- Credit any starter code you reuse: "Keane & Keith synthetic data, Alfrd".

## Item briefs

**1. bank_card**: `clients/larkhall/bank/2026-{09,10,11}.csv` and `card/Thameside_Card_*.pdf`.
Start from `starter/read_bank_a.py` (credit it). Files are cp1252, not UTF-8. Amount = credit − debit.
Rule order matters: `INTL PAY FEE` must be typed `fee` before any supplier rule matches it.
Test: opening balance + sum of amounts = closing balance for each month. Card PDFs: one record per
statement line, `type: card_payment`.

**2. stripe**: `stripe/balance_change_from_activity_*.csv` and `payout_reconciliation_*.csv`.
One record per charge/refund/fee (gross, fee, net); `documents` empty here, the matcher links payouts.
Test: per `automatic_payout_id`, sum of net = the STRIPE PAYMENTS credit in the bank on that date.

**3. till**: `till/items-*.csv` (TillPoint). Brixton market stall sales. Note Hot Drinks lines carry
no Tax: that is the VAT finding (hot takeaway drinks are standard-rated). Keep the Tax field as read,
do not correct it. Cash deposits are `CASH` lines in the bank. Test: daily gross agrees with the
TILLPOINT payout lines in the bank (card) or is flagged as cash.

**4. sales_invoices**: `sales-invoices/LCR-*.pdf` (75), `exports/Commercial_Invoice_*`, `remittances/*.pdf`.
Use pdfplumber. The plan says the template changed on 15 Oct; text extraction looked identical either
side, so test both an early (LCR-1201) and a late invoice. LCR-1246 is in USD. LCR-1247 does not exist
(gap in the sequence): report it, do not invent it. Remittances: Pilgrim's of 2026-11-09 pays
LCR-1218, 1224 and 1231 in one payment, so `references` is a list; Halfmoon pays "LESS 7.00 FEE".
Test: net + VAT = total on every invoice; remittance lines sum to "Total Sent".

**5. bills**: `bills/*.pdf` (45) and `bills/e-invoices/BCI-*.xml` (UBL). Don't double count: the
XML and the PDF of the same BCI number are one document (prefer XML, cite both in a README note).
August green coffee bills are priced per lot with no kg. BCI-5512 charges 20% VAT on green coffee,
which is zero-rated: read it as charged. Meridian bills are USD. Waybill weights are gross
(cartons included), not coffee kg. Test: line totals + VAT = bill total.

**6. payroll_loan_prices**: `payroll/Payloom_Summary_*` and payslips, `loan/Alderway_Loan_Schedule_*`,
`insurance/*`, `price-lists/*`. Documents, plus records only if a file is itself a ledger.
Test: payroll net pay = the SALARY lines in the bank; loan instalment = ALDERWAY debits (£600 a month).

**7. spreadsheet**: `spreadsheet/Larkhall accounts 2026-27.xlsx`, tabs Sales, Online, Market, Costs,
Green coffee, Wages, VAT, Cafes, Bank, Notes, Old. This is Maya's own view, not evidence: emit
documents (one per tab) with `source.pages` = tab index, and put the Cafes tab rows in a README.
The Cafes tab claims about 942 kg/month; invoices show about 897. Report the gap; do not reconcile it.
Skip "Old". Test: the Bank tab's closing balance vs the bank CSV (report the difference).

**8. messages**: `email/*.eml` (43), `whatsapp/*/_chat.txt`, and `this-week/larkhall/{email,whatsapp,transcripts}`.
Start from `ingest/stubs/make_stubs.py` `messages()`. WhatsApp lines contain U+200E: strip before
parsing; multi-line messages continue on lines without a `[date, time]` prefix. A voice note
`<attached: NNN-AUDIO-....opus>` maps to `transcripts/<same stem>.txt`, channel `voice_note`, body =
transcript. The this-week chat is a superset of the clients chat: same id for the same timestamp,
keep the this-week copy. Bluebell's "new bank details" email comes from `bluebell-coffee.test`
(real one: `bluebellcoffee.test`): keep the sender exactly as written. Test: every .eml read, ids unique.

**9. general**: a fallback reader for files no other item claims (receipts/*.jpg|pdf, insurance,
anything new in this-week/). Emits one document per file with `doc_type: other` and whatever
total/date it can read, else null. It must list the files it skipped. Test: every file in the pack
for larkhall is claimed by exactly one reader (walk the tree, compare with all readers' sources).

**10. matcher**: exposes `link(combined)` only (`read` returns `{}`). Fills each bank record's
`documents` with the ids it pays: `LCR-NNNN` in the description, remittance references (one bank line
→ several invoices), Stripe payout → its charges, bills by amount ± date window (exact amount, within
14 days; USD bills via the INTL PAY line and its separate fee). Never guess on ties: leave unmatched
and list it in `ingest/matcher/UNMATCHED.md`. Test: the overdue set it leaves (Corner Cup ×2,
Little Fern, Peckham Rye, £5,038.40) matches the hand check.
