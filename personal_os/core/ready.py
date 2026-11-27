"""Getting ready for work in one go: "activate work mode", "get ready for work", "I'll be at the
desk in 5". Work mode goes on, your work apps open (modes.work_apps: Claude and Brave unless
you change it), and the model loads onto the GPU and reads Donna's prompt, so the first thing
you ask at the desk is answered in seconds instead of about 30.

By rules (actions/agent.py), the same typed, spoken or from your phone on Telegram
(integrations/telegram.py). "Switch to work mode" stays just the mode.
"""

from __future__ import annotations

import contextlib
import re
import threading
from typing import TYPE_CHECKING

from personal_os.core import modes
from personal_os.core.logging import get_logger

if TYPE_CHECKING:
    from personal_os.actions.executor import Executor

_log = get_logger(__name__)

_DESK = r"(?:the|my)\s+(?:desk|pc|laptop|computer)"
_ASKED = re.compile(
    r"\b(?:activate|start|turn\s+on|enable|begin|kick\s+off)\s+(?:the\s+)?work\s*mode\b"
    r"|\bget\s+(?:me\s+|things\s+|everything\s+|it\s+all\s+)?(?:my\s+)?(?:work\s+)?"
    r"(?:setup\s+|desk\s+|pc\s+|laptop\s+|computer\s+)?ready\s+for\s+(?:work|me)\b"
    r"|\b(?:set\s+up|prep|prepare|ready)\s+(?:my\s+|the\s+)?(?:work\s*(?:space|setup|station)|desk|"
    r"work\s+stuff)\b"
    rf"|\bi'?(?:ll|\s+will)\s+be\s+(?:at|on|back\s+(?:at|on))\s+{_DESK}\b"
    rf"|\b(?:i'?m|i\s+am)\s+(?:heading|coming|getting)\s+(?:to|back\s+to)\s+{_DESK}\b",
    re.I,
)


def asked(text: str) -> bool:
    return bool(_ASKED.search(" ".join(text.split())))


def _open_already(executor: Executor, app: str) -> bool:
    """Is a window of `app` open already (so it isn't started twice)?"""
    a = app.lower()
    try:
        wins = executor.desktop.app_windows()
    except Exception:
        return False
    return any(a in (w.exe or "").lower() for w in wins)


def load_model(executor: Executor, *, background: bool = True) -> str:
    """Load the chat model onto the GPU and have it read Donna's prompt; the reply part."""
    from personal_os.actions import agent

    provider = executor.provider
    if provider is None or not executor.config.llm.enabled:
        return "The local model is off, so there's nothing to load."
    system = agent.agent_prompt(executor)  # here: the database is this thread's

    def go() -> None:
        try:
            prime = getattr(provider, "prime", None)
            if prime is not None:
                prime(system)
            provider.warm(keep_alive="60m")  # after priming: stays an hour, prompt still read
            _log.info("ready for work: model loaded")
        except Exception as exc:
            why = {"exc_type": type(exc).__name__}
            _log.warning("ready: model didn't load", extra={"fields": why})

    if background:
        threading.Thread(target=go, name="pos-ready", daemon=True).start()
    else:
        go()
    return "The model is loading onto the GPU: ready in under a minute."


def get_ready(executor: Executor, *, background: bool = True) -> str:
    from personal_os.actions.base import Origin

    rt = executor.runtime_dir
    modes.set_mode(rt, "work", by="ready", now=executor.clock.now())
    opened: list[str] = []
    already: list[str] = []
    failed: list[str] = []
    for app in executor.config.modes.work_apps:
        if _open_already(executor, app):
            already.append(app)
            continue
        out = None
        with contextlib.suppress(Exception):
            out = executor.request("open_app", {"app": app}, origin=Origin.PLANNED,
                                   request_text=f"get ready for work: open {app}")  # fmt: skip
        (opened if out is not None and out.ok else failed).append(app)
    parts = ["Work mode is on."]
    if opened:
        parts.append(f"Opened {_names(opened)}.")
    if already:
        parts.append(f"{_names(already)} {'was' if len(already) == 1 else 'were'} open already.")
    if failed:
        parts.append(f"I couldn't open {_names(failed)}.")
    parts.append(load_model(executor, background=background))
    return " ".join(parts)


def _names(apps: list[str]) -> str:
    shown = [a[:1].upper() + a[1:] for a in apps]
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]
