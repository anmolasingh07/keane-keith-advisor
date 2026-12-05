# Larkhall Advisor app (agent + app)

```sh
python -m engine          # writes out/facts.json and out/flags.json from the pack
python -m app             # http://127.0.0.1:8001
python -m agent.watcher   # optional: reruns everything when a file lands in data/this-week/
```

Optional: `export ANTHROPIC_API_KEY=...` lets Claude phrase answers in the ask box. Its text goes through the
same number validator (`agent/narrator.py: validate`) and the checked template answer is shown if Claude
writes any number that is not in `out/facts.json`.

Screens:
- **Maya's briefing** (`/`): why cash fell while sales grew, every figure links to its source rows; ask box; only
  flags Fiona accepted.
- **Source drawer** (`/fact?id=…`, `/source?ref=…`): the rows behind a number and the original file.
- **Fiona's approvals** (`/fiona`): every engine flag, VAT estimate and Bluebell bank-change first; decisions saved
  in `out/decisions.json`.
- **Steamline what-if** (`/steamline`): change volume, payment days and price; reruns `engine.scenario`.
- **What changed** (`/changes`): diff of facts and flags after the last this-week rerun.

Demo of a file arriving: move `data/this-week/larkhall/transcripts/00000008-AUDIO-2026-12-02-07-41-00.txt`
out, run `python -m engine`, start the watcher, then move it back. The unexplained £300 withdrawal flag clears.

Tests: `python -m unittest agent.test_narrator agent.test_watcher app.test_app`
