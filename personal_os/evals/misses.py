"""Donna's likely misses, found in her own voice history, so you don't have to point each one out.

    uv run personal-os voice misses            # the last 24 hours
    uv run personal-os voice misses --days 3

A turn is flagged when it shows a sign of having gone wrong, each sign from a real miss:

    rephrased     you said something close to it again within a minute ("pause music" then
                  "pause the music"), or started the next turn with "no", "I said", "I meant"
    gave up       she answered "I'm not sure how to help", "I couldn't", "I didn't catch",
                  "I don't have data", "something went wrong"
    unheard       nothing was heard, or only a word or half a sentence
    unanswered    a yes-or-no question got no answer, or a confirmation was declined
    slow          it took over 30 s (a rule that took over 5 s)
    error         the turn failed

Each flagged turn can become a bench case (docs/BENCH.md): `--cases` writes drafts to
<data dir>/bench/proposed_cases.toml, with what you said and what happened, and a line to
fill in with what she should have done. Nothing here leaves your machine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

REPHRASE_S = 60.0
SLOW_S = 30.0
SLOW_RULE_S = 15.0  # a song by rules waits for YouTube Music to load (8-11 s)
_GAVE_UP = re.compile(
    r"i'?m not sure how to help|i couldn'?t|i didn'?t catch|i only caught|i don'?t have data|"
    r"something went wrong|i haven'?t done that|i can'?t do things later|couldn'?t work that out|"
    r"i didn'?t hear (?:a yes or no|an answer)|i still couldn'?t tell",
    re.I,
)
_CORRECTION = re.compile(
    r"^\W*(?:no+|nope|not that|wrong|i said|i meant|i asked|that'?s not|actually|i wanted)\b", re.I
)
_UNHEARD = {"nothing heard", "incomplete", "asked again (one word)"}
_WORD = re.compile(r"[a-z0-9']+")


@dataclass
class Miss:
    at: datetime
    heard: str
    reply: str
    route: str
    total_s: float
    reasons: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - {"the", "a", "an", "my", "please", "donna", "to"}


def similar(a: str, b: str) -> bool:
    """The same request said again: most of the words shared."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


def _at(entry: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(entry.get("at")))
    except ValueError:
        return None


def find(entries: list[dict[str, Any]], since: datetime | None = None) -> list[Miss]:
    """The flagged turns among `entries` (the voice history, oldest first)."""
    out: list[Miss] = []
    for i, e in enumerate(entries):
        at = _at(e)
        if at is None or (since is not None and at < since) or e.get("quiet"):
            continue
        heard, reply = str(e.get("heard") or ""), str(e.get("reply") or "")
        route, took = str(e.get("route") or ""), float(e.get("total_s") or 0.0)
        m = Miss(at, heard, reply, route, took, trace=[str(t) for t in e.get("trace") or []])
        nxt = entries[i + 1] if i + 1 < len(entries) else None
        nxt_at = _at(nxt) if nxt else None
        if nxt is not None and nxt_at is not None and heard:
            soon = (nxt_at - at).total_seconds() <= REPHRASE_S
            nxt_heard = str(nxt.get("heard") or "")
            if soon and (similar(heard, nxt_heard) or _CORRECTION.match(nxt_heard)):
                m.reasons.append(f"rephrased: then you said “{nxt_heard[:80]}”")
        if reply and _GAVE_UP.search(reply):
            m.reasons.append("gave up")
        if route in _UNHEARD or route.startswith("ignored"):
            m.reasons.append("unheard")
        if "declined" in reply or "didn't hear a yes or no" in reply:
            m.reasons.append("unanswered")
        if e.get("error"):
            m.reasons.append(f"error: {str(e['error'])[:80]}")
        handled = float(e.get("handle_s") or took)
        if handled > SLOW_S or (route == "fast" and handled > SLOW_RULE_S):
            m.reasons.append(f"slow: {handled:.0f} s")
        if m.reasons:
            out.append(m)
    return out


def report(misses: list[Miss], since: datetime) -> str:
    if not misses:
        return f"No likely misses since {since:%a %d %b %H:%M}."
    lines = [f"{len(misses)} likely miss{'es' * (len(misses) != 1)} since {since:%a %d %b %H:%M}:"]
    for m in misses:
        lines.append(
            f"\n{m.at.astimezone():%a %H:%M}  “{m.heard[:100]}”  ({m.route}, {m.total_s:.0f} s)"
        )
        lines.append(f"  said: {m.reply[:140] or '(nothing)'}")
        lines.append("  why:  " + "; ".join(m.reasons))
    return "\n".join(lines)


def _slug(text: str) -> str:
    return "-".join(_WORD.findall(text.lower())[:5]) or "turn"


def draft_cases(misses: list[Miss], path: Path) -> int:
    """Append bench case drafts for these misses (skipping ones already drafted)."""
    have = path.read_text("utf-8") if path.exists() else ""
    blocks = []
    for m in misses:
        if not m.heard or f"say = {_toml(m.heard)}" in have:
            continue
        origin = f"{m.at.astimezone():%d %b %H:%M}: said {m.reply[:90]!r}; " + "; ".join(m.reasons)
        blocks.append(
            "\n[[case]]\n"
            f'id = "miss-{m.at.astimezone():%m%d-%H%M}-{_slug(m.heard)}"\n'
            f"say = {_toml(m.heard)}\n"
            f"from = {_toml(origin)}\n"
            '# What should she have done? e.g. calls = [{ tool = "..." }], reply = ["..."]\n'
            "max_s = 15\n"
        )
    if blocks:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write("".join(blocks))
    return len(blocks)


def _toml(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def recent(
    runtime_dir: Path, days: float = 1.0, now: datetime | None = None
) -> tuple[list[Miss], datetime]:
    from personal_os.voice.main import HISTORY_KEEP, history

    now = now or datetime.now().astimezone()
    since = now - timedelta(days=days)
    return find(history(runtime_dir, HISTORY_KEEP), since), since
