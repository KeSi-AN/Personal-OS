"""What the phone app can do on the PC with a tap, without asking Donna in words (ADR-098):
switch modes, take a break, music and volume, lock the PC, reminders and to-dos, pause capture,
keep the model on the GPU, sync projects, get ready for work.

Only what's listed here, and every tool still goes through the executor (actions/executor.py):
its tier, its checks and the action log, with nobody at the PC to confirm, so only what needs no
yes ever runs. The status the app shows (mode, break, music, volume, battery...) is `state`.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from personal_os.core.clock import Clock

# The tools the app may call directly, and the arguments each may take. Anything else is refused.
TOOLS: dict[str, set[str]] = {
    "set_mode": {"mode"},
    "music": {"action"},
    "media": {"action", "times"},
    "set_volume": {"percent"},
    "set_brightness": {"percent"},
    "lock_screen": set(),
    "set_reminder": {"text", "minutes", "at"},
    "cancel_reminder": {"which", "reminder_id", "all"},
    "todo_add": {"text", "project", "minutes", "at"},
    "todo_done": {"which", "project"},
    "project_note": {"project", "text"},
    "open_app": {"app"},
    "close_app": {"app"},
    "project_resume": {"project"},
    "end_rest": set(),
}
# Done here, not by a tool.
OWN = {"break", "snooze_nudges", "pause_capture", "resume_capture", "keep_on_gpu",
       "sync_projects", "ready"}  # fmt: skip
MAX_BREAK = 240


def allowed(action: str) -> bool:
    return action in TOOLS or action in OWN


def do(
    action: str,
    args: dict[str, Any],
    *,
    executor: Any,
    conn: sqlite3.Connection,
    clock: Clock,
    ready: Callable[[], str],
    gpu: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run one action; {"ok": bool, "text": what to show}."""
    from personal_os.actions.base import Origin

    cfg = executor.config
    rt = cfg.runtime_dir
    if action in TOOLS:
        clean = {k: v for k, v in (args or {}).items() if k in TOOLS[action]}
        out = executor.request(action, clean, origin=Origin.USER,
                               request_text=f"from the Donna app: {action}")  # fmt: skip
        if out.status in ("declined", "pending"):
            return {"ok": False, "text": "That needs your yes at the PC."}
        return {"ok": bool(out.ok), "text": out.message}
    if action == "break":  # Donna goes quiet and won't nudge you
        from personal_os.core import nudge
        from personal_os.voice import rest

        minutes = max(1, min(int(args.get("minutes") or 15), MAX_BREAK))
        rest.start(rt, minutes)
        nudge.snooze(rt, minutes, clock.now())
        back = (clock.now() + timedelta(minutes=minutes)).astimezone()
        said = f"Break till {back:%H:%M}: Donna is quiet and won't nudge you."
        return {"ok": True, "text": said}
    if action == "snooze_nudges":
        from personal_os.core import nudge

        minutes = max(1, min(int(args.get("minutes") or 30), MAX_BREAK))
        until = nudge.snooze(rt, minutes, clock.now()).astimezone()
        return {"ok": True, "text": f"No nudges till {until:%H:%M}."}
    if action in ("pause_capture", "resume_capture"):
        from personal_os.core import pause
        from personal_os.core.wiring import build_pipeline

        if action == "pause_capture":
            minutes = int(args.get("minutes") or 0)
            span = timedelta(minutes=minutes) if minutes else None
            marker = pause.pause(conn, clock, runtime_dir=rt, duration=span)
            text = f"Capture paused for {minutes} minutes." if minutes else "Capture paused."
        else:
            marker = pause.resume(conn, clock, runtime_dir=rt)
            text = "Capture resumed."
        build_pipeline(cfg, conn, clock).process([marker])
        return {"ok": True, "text": text}
    if action == "keep_on_gpu":
        from personal_os.config.loader import set_value

        on = bool(args.get("on"))
        set_value("llm.keep_on_gpu", on)
        if gpu is not None:
            gpu()
        return {"ok": True, "text": "The model stays on the GPU." if on
                else "The model will be unloaded from the GPU."}  # fmt: skip
    if action == "sync_projects":
        from personal_os.projects import sync

        return {"ok": True, "text": sync.sync(conn, clock, rt).said()}
    if action == "ready":
        return {"ok": True, "text": ready()}
    return {"ok": False, "text": "Not something the app can do."}


def state(cfg: Any, conn: sqlite3.Connection, clock: Clock) -> dict[str, Any]:
    """What the app's controls show: each part is best effort (a part that can't be read is
    left out, never a failure)."""
    from personal_os.config.loader import load_config
    from personal_os.core import modes, nudge, pause
    from personal_os.voice import rest

    rt = cfg.runtime_dir
    out: dict[str, Any] = {"mode": modes.current(rt)}
    with contextlib.suppress(Exception):
        ends = rest.until(rt)
        if ends and ends > time.time():
            out["break_until"] = datetime.fromtimestamp(ends).astimezone().isoformat()
    with contextlib.suppress(Exception):
        snoozed = nudge._state(rt).get("snoozed_until")
        if snoozed and datetime.fromisoformat(snoozed) > clock.now():
            out["nudges_until"] = snoozed
        out["nudge_showing"] = nudge.showing(rt)
    with contextlib.suppress(Exception):
        present, until = pause.paused_until(conn)
        if present and (until is None or until > clock.now()):
            out["capture_paused"] = True
            out["capture_until"] = until.isoformat() if until else None
    with contextlib.suppress(Exception):
        out["keep_on_gpu"] = bool(load_config().llm.keep_on_gpu)
    with contextlib.suppress(Exception):
        from personal_os.platform import media_sessions

        playing = [s for s in media_sessions.sessions() if s.title]
        if playing:
            s = next((x for x in playing if x.playing), playing[0])
            out["music"] = {"title": s.title, "artist": s.artist, "playing": s.playing}
    with contextlib.suppress(Exception):
        from personal_os.actions.desktop import default_desktop

        out["volume"] = default_desktop().get_volume()
    with contextlib.suppress(Exception):
        import psutil

        b = psutil.sensors_battery()
        if b is not None:
            out["battery"] = {"percent": round(b.percent), "charging": bool(b.power_plugged)}
    with contextlib.suppress(Exception):
        from personal_os.actions import reminders

        out["reminders"] = len(reminders.pending(conn))
    return out
