# Engine headline

`python -m engine` writes `out/headline.json` from the generated `facts.json` and
`flags.json`. The briefing and narrator can use these fields:

- `bank_fall`: `opening_balance` (end-August), `closing_balance` (end-November)
  and `change` (closing less opening).
- `cash_bridge_causes`: September–November estimated operating profit, the three
  largest negative profit-to-cash adjustments, the remaining adjustments grouped
  as other timing, and the reconciled bank change. Each signed GBP line includes
  its contributing `fact_ids` and their record IDs in `sources`.
- `cash_bridge_sentence`: a plain-English summary of the same bridge lines.
- `steamline`: `lowest_balance` and `lowest_date` in the forecast.
- `working_capital_gap`: the `baseline` and `steamline` shortfalls against the
  scenario's minimum cash buffer. A missing fact yields `null` and a note.
- `break_even_price`: Steamline's direct-cost break-even price per kg.
- `top_flags`: up to three unmodified engine Flags. The BCI-5512 correction
  takes precedence, followed by pending Holds and pending reviews addressed to
  Fiona (alphabetical within each group).

Each non-null single-fact excerpt includes `fact_id`, `label`, `value`, `unit` and the
original record IDs in `sources`.
