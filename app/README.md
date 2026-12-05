# Larkhall Advisor app (agent + app)

```sh
python -m engine          # writes out/facts.json and out/flags.json from the pack
python -m app             # http://127.0.0.1:8001
python -m agent.watcher   # optional: reruns everything when a file lands in data/this-week/
```

Optional: set `GEMINI_API_KEY` to use Gemini 2.5 Flash in the ask box. Set `LLM_PROVIDER=anthropic`
and `ANTHROPIC_API_KEY` to use Claude instead. Python fills and verifies figures from engine facts
and the question's calculation ledger; if the model is unavailable, the app shows a checked fallback.

Screens:
- **Maya's briefing** (`/`): why cash fell while sales grew, every figure links to its source rows; ask box; only
  flags Fiona accepted.
- **Source drawer** (`/fact?id=…`, `/source?ref=…`): the rows behind a number and the original file.
- **Fiona's approvals** (`/fiona`): every engine flag, VAT estimate and Bluebell bank-change first; decisions saved
  in `out/decisions.json`.
- **Simulation & forecasting** (`/simulate`, `/steamline` redirects): change volume, payment days and price; reruns
  `engine.scenario` and projects sales, margin and the bank for each volume. The advisor chat answers decision
  questions in the on-screen scenario through `agent.ask`.
- **What changed** (`/changes`): diff of facts and flags after the last this-week rerun.

Demo of a file arriving: move `data/this-week/larkhall/transcripts/00000008-AUDIO-2026-12-02-07-41-00.txt`
out, run `python -m engine`, start the watcher, then move it back. The unexplained £300 withdrawal flag clears.

Tests: `python -m unittest agent.test_narrator agent.test_watcher app.test_app`
