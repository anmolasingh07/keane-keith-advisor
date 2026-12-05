# Keane & Keith Advisor

An Alfrd × Cognition hackathon project for Larkhall reconciliation and management advice. The current starting point is **Larkhall Close**: Fiona’s local workspace for draft VAT, Stripe payout reconciliation and evidence review. Nothing is sent to HMRC, suppliers or a bank.

## Run locally

You’ll need Python 3.10+, Git, the GitHub CLI and unzip:

```sh
git clone https://github.com/anmolasingh07/keane-keith-advisor.git
cd keane-keith-advisor
gh release download v1.0 -R 1337Xcode/alfrd-keane-keith-pack -p kk-larkhall.zip
unzip -q kk-larkhall.zip -d data
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). No API key or model is needed. You can pass `--port`, `--data` (the extracted archive root) and `--db` (the local SQLite path). This is a single-reviewer tool intended for local use, not an authenticated multi-user service.

Requests are accepted for `localhost` and `127.0.0.1` by default. For a trusted preview or proxy, set `ALLOWED_HOSTS` to a comma-separated list of hostnames without ports before starting the app (for example, `ALLOWED_HOSTS=preview.example.test python app.py`). A leading dot, like `.example.test`, allows all subdomains of that suffix; prefer exact hosts unless you trust the entire suffix. This is not authentication; do not expose the workspace publicly.

## Try the workflow

1. In **Sep–Nov 2026**, open **Box 1**, select a sales invoice or Saturday market item, and follow its file/page or file/row link. The source page also provides the original file.
2. In **Jun–Aug 2026 → Payouts**, open **3 July**: £1,920.00 sales, minus £45.00 refunds and £36.40 fees, gives the £1,838.60 bank credit.
3. In **Sep–Nov → This week**, see Maya’s voice-note transcript and the new chat lines. The £300 cash withdrawal links to her float explanation in **Review queue**. The new photos need manual verification. Add a CSV to `data/this-week/larkhall/` and click **Re-scan files**: bank, Stripe and TillPoint files are recognized by normalized headers, not filenames. Unrecognized files or layouts are flagged. The release contains no new Larkhall payout CSV in this folder.
4. In **Review queue**, accept or reject a finding and refresh to see the persisted decision. The Brewline invoice is initially held out; accepting its **tax evidence** adds £53.00 to Box 4 and £265.00 to Box 7. Reopen to undo. No decision changes a bank match, moves money or approves a payment.

## Rules and limits

- **Payouts:** group the Stripe payout report by payout ID; each row must satisfy gross less fee equals net. Match one unused GBP Stripe bank credit for that net amount from the preceding day through three days after the payout date. Review ambiguous, mismatched or unpaired records. Stripe sales use the **activity date**, including signed refunds; an unresolved dispute is not automatically treated as a refund.
- **Market:** use TillPoint item categories, not the blank tax column. Hot drinks are standard-rated (VAT fraction 1/6); beans are zero-rated. Apply the card hot-drinks proportion to cash, using bank deposits or the cash-tin workbook where the deposit is out of view. TillPoint settles next working day less 1.75%; the reference holiday calendar handles 31 August.
- **Invoices:** use tax-point dates and stated VAT on text-extractable invoices and receipts. Convert USD at the pack’s invoice-month HMRC rate; require a corresponding waybill for zero-rated Halfmoon exports. An invoice-number reference links to the bank where present; this is not an accounts receivable or accounts payable aging ledger. Bluebell PDF invoices are counted once, not again from the corresponding UBL copies.
- **Purchases:** do not infer VAT or book a purchase from the cost tracker, card statement, an unprocessed image, or a naked bank payment. Processing fees are shown without an input VAT claim. Box 7 is a supported subset, not a complete expense ledger. Boxes 6 and 7 truncate pence; Box 5 shows the absolute payable or reclaim amount.
- **Evidence is untrusted:** incoming plain-text messages and PDF text stay inert; external links and embedded instructions are not followed. The Bluebell bank-detail request is held for independent verification and cannot change payment instructions. Accept/Reject records a reviewer’s disposition; it does not manufacture missing evidence.
- **Worked validation:** sums independently posted raw sales to the filed Boxes 1, 3 and 6 and matches 13/13 Stripe payouts. All nine filed figures are recomputed from Tom’s signed W2/W3 category rows, without taking totals from the filed return. The independent raw purchase reconstruction is lower than the signed control (Box 4 by £249.27; Box 7 by £9,628), shown explicitly in the app rather than silently filled from the control. The September–November draft does not use these historical control amounts or Maya’s rough VAT estimate.

## Tests

With the data pack extracted as above:

```sh
python -m unittest -v
```

**Data attribution:** “Keane & Keith synthetic data, Alfrd” © 2026, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), downloaded unmodified from the [v1.0 release](https://github.com/1337Xcode/alfrd-keane-keith-pack/releases/tag/v1.0). The data is not vendored in this repository. The pack’s starter code carries its own MIT license and is not copied here.
