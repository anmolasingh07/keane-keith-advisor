"""This-week watcher: when a file lands in data/this-week/, rerun the engine and record what changed.

    python -m agent.watcher          # poll every 3 s and rerun on change
    python -m agent.watcher --once   # rerun now and print the diff

The diff is written to out/changes.json and shown in the app under "What changed".
"""
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"


def week_dir():
    for base in (ROOT / "data" / "pack", ROOT / "data"):
        if (base / "this-week").is_dir():
            return base / "this-week"
    return ROOT / "data" / "this-week"


def snapshot_files(folder=None):
    folder = Path(folder or week_dir())
    return {str(p.relative_to(folder)): p.stat().st_mtime for p in sorted(folder.rglob("*")) if p.is_file()} \
        if folder.is_dir() else {}


def _load(out):
    facts = json.loads((out / "facts.json").read_text()) if (out / "facts.json").is_file() else []
    flags = json.loads((out / "flags.json").read_text()) if (out / "flags.json").is_file() else []
    return {f["id"]: f for f in facts}, {f["key"]: f for f in flags}


def diff(before, after):
    (bf, bg), (af, ag) = before, after
    changed = [k for k in af if k in bf and af[k]["value"] != bf[k]["value"]]
    return {
        "facts_new": sorted(k for k in af if k not in bf),
        "facts_removed": sorted(k for k in bf if k not in af),
        "facts_changed": [{"id": k, "label": af[k]["label"], "before": bf[k]["value"], "after": af[k]["value"]}
                          for k in sorted(changed)],
        "flags_new": [{"key": k, "title": ag[k]["title"]} for k in ag if k not in bg],
        "flags_removed": [{"key": k, "title": bg[k]["title"]} for k in bg if k not in ag],
    }


def rerun(out=OUT, files_before=None):
    """Rerun the engine in a fresh process (no cached Close), diff facts and flags, save out/changes.json."""
    out = Path(out)
    before = _load(out)
    proc = subprocess.run([sys.executable, "-m", "engine"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    after = _load(out)
    files_now = snapshot_files()
    result = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ok": proc.returncode == 0,
              "engine_output": (proc.stdout + proc.stderr)[-2000:],
              "files_new": sorted(set(files_now) - set(files_before or files_now)),
              "files_changed": sorted(k for k in files_now if files_before and k in files_before
                                      and files_now[k] != files_before[k]),
              **diff(before, after)}
    (out / "changes.json").write_text(json.dumps(result, indent=2, default=str))
    return result


def watch(interval=3.0):
    seen = snapshot_files()
    print(f"Watching {week_dir()} ({len(seen)} files). Drop a file in to rerun.")
    while True:
        time.sleep(interval)
        now = snapshot_files()
        if now != seen:
            r = rerun(files_before=seen)
            print(f"[{r['at']}] files new {r['files_new']}; facts +{len(r['facts_new'])} "
                  f"~{len(r['facts_changed'])} -{len(r['facts_removed'])}; flags +{len(r['flags_new'])}")
            seen = now


if __name__ == "__main__":
    if "--once" in sys.argv:
        print(json.dumps(rerun(), indent=2, default=str)[:4000])
    else:
        watch()
