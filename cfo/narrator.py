"""The only place a language model touches the output, and it can only reword.

1. `render()` builds the message from the Advice with a plain template. Every number in it came from code.
2. `polish()` optionally asks Claude to rewrite that message in Maya's tone.
3. `number_guard()` rejects the rewrite if it contains any number that is not already in the template.
   A rejected rewrite falls back to the template, and the rejection is shown to Fiona.
"""
from __future__ import annotations

import os
import re

from .insights import Advice

NUM = re.compile(r"(?<![\w.])-?£?\d[\d,]*(?:\.\d+)?%?")


def _norm(tok: str) -> str:
    t = tok.replace("£", "").replace(",", "").replace("%", "").lstrip("-")
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return t


def numbers(text: str) -> set[str]:
    return {_norm(t) for t in NUM.findall(text)}


def render(a: Advice, approved_by: str | None = None) -> str:
    out = [a.headline, ""]
    if a.lines:
        out.append("How I got there:")
        out += [f"• {l.text}" for l in a.lines]
        out.append("")
    if a.assumed:
        out.append("What I assumed:")
        out += [f"• {l.text}" for l in a.assumed]
        out.append("")
    if a.unknown:
        out.append("What I can't tell from your books:")
        out += [f"• {l.text}" for l in a.unknown]
        out.append("")
    if a.actions:
        out.append("What I'd do next:")
        out += [f"{i}. {x['text']}" for i, x in enumerate(a.actions, 1)]
        out.append("")
    out.append(f"Checked by {approved_by} at Keane & Keith." if approved_by else "Fiona will check this before you rely on it.")
    return "\n".join(out)


def number_guard(candidate: str, source: str) -> list[str]:
    """Numbers in `candidate` that do not appear in `source`. Empty list = safe."""
    allowed = numbers(source)
    return sorted(n for n in numbers(candidate) if n not in allowed)


SYSTEM = """You rewrite a draft message from an accounting firm to its client, Maya, who runs a small coffee roastery.
Rules:
- Keep every number exactly as written. Do not add, round, recompute or combine numbers. Do not write any number that is not in the draft.
- Keep every section: the answer, how it was worked out, what was assumed, what cannot be told, what to do next, and the final line about the accountant checking it.
- Plain, warm, short sentences, as you would write on WhatsApp. No jargon. British English.
- Do not give advice that is not in the draft."""


def polish(text: str) -> tuple[str, dict]:
    """Ask Claude to reword. Returns (text, report). Falls back to the template on any problem."""
    report = {"used_model": False, "rejected_numbers": [], "reason": ""}
    if os.environ.get("CFO_NO_LLM"):
        report["reason"] = "model disabled (CFO_NO_LLM)"
        return text, report
    try:
        import anthropic
        client = anthropic.Anthropic()
        resp = client.beta.messages.create(
            model=os.environ.get("CFO_MODEL", "claude-opus-5-5"),
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            system=SYSTEM,
            messages=[{"role": "user", "content": f"Draft:\n\n{text}"}],
        )
        if resp.stop_reason == "refusal":
            report["reason"] = "model declined"
            return text, report
        cand = "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception as e:  # no credentials, no network, etc.
        msg = str(e)
        report["reason"] = ("no Anthropic credentials: set ANTHROPIC_API_KEY to let Claude word it"
                            if "authentication" in msg.lower() else f"model unavailable: {type(e).__name__}")
        return text, report
    bad = number_guard(cand, text)
    if bad:
        report.update(rejected_numbers=bad, reason="rewrite introduced numbers not in the computed draft")
        return text, report
    report["used_model"] = True
    return cand, report
