"""Syncing projects: find new repos, and read what each project's docs say (projects/docs.py).

Only when you choose (config [projects] sync): "manual" (the default: "sync my projects", the
dashboard's Sync button, `personal-os projects sync`), "daily" (at sync_at, or the first chance
after), or "start" (when capture starts). Nothing is read at start unless you chose that.

If you haven't synced yet today, a reminder is shown once, after remind_after, so the
project briefs don't quietly go stale.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path

from personal_os.config.schema import ProjectsConfig
from personal_os.core.clock import Clock
from personal_os.projects import docs
from personal_os.projects.registry import NONE_PROJECT, ensure_repo_projects, load_projects
from personal_os.storage import repo

LAST_KEY = "projects.last_sync"
REMINDED_KEY = "projects.sync_reminded"  # the day a reminder was shown
ALERT_PREFIX = "sync-"  # the reminder's alert on the island


@dataclass
class SyncReport:
    projects: int  # with a folder that was read
    docs_changed: int
    new_projects: int
    at: datetime

    def said(self) -> str:
        changed = (
            f"{self.docs_changed} doc{'s' * (self.docs_changed != 1)} changed"
            if self.docs_changed
            else "nothing changed in their docs"
        )
        new = f", {self.new_projects} new" if self.new_projects else ""
        n = f"{self.projects} project{'s' * (self.projects != 1)}"
        return f"Synced {n}{new}: {changed}. Their notes update in the background."


def sync(conn: sqlite3.Connection, clock: Clock, runtime_dir: Path | None = None) -> SyncReport:
    """Find new repos and read every project's docs. `runtime_dir`: also take a "you haven't
    synced today" reminder off the island."""
    before = {p.id for p in load_projects(conn)}
    ensure_repo_projects(conn, clock)
    projects = [p for p in load_projects(conn) if p.id != NONE_PROJECT and p.roots]
    read = changed = 0
    for p in projects:
        root = Path(p.roots[0])
        if not root.is_dir():
            continue
        read += 1
        changed += docs.store(conn, p.id, docs.read(root), clock)
    now = clock.now()
    repo.set_setting(conn, LAST_KEY, now.isoformat(), clock)
    if runtime_dir is not None:
        for f in (runtime_dir / "alerts").glob(f"{ALERT_PREFIX}*.json"):
            f.unlink(missing_ok=True)
    return SyncReport(read, changed, len({p.id for p in projects} - before), now)


def last(conn: sqlite3.Connection) -> datetime | None:
    value = repo.get_setting(conn, LAST_KEY)
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def synced_today(conn: sqlite3.Connection, now: datetime) -> bool:
    at = last(conn)
    return at is not None and at.astimezone().date() == now.astimezone().date()


def _clock(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def due(conn: sqlite3.Connection, cfg: ProjectsConfig, now: datetime) -> bool:
    """Should the daemon sync now, by your schedule? ("start" is handled at start.)"""
    if cfg.sync != "daily" or synced_today(conn, now):
        return False
    return now.astimezone().time() >= _clock(cfg.sync_at)


def remind_due(conn: sqlite3.Connection, cfg: ProjectsConfig, now: datetime) -> bool:
    """A "you haven't synced today" reminder: once a day, after remind_after, only if not
    synced, and not when the daily sync will do it anyway."""
    if not cfg.remind or synced_today(conn, now):
        return False
    local = now.astimezone()
    if local.time() < _clock(cfg.remind_after):
        return False
    if cfg.sync == "daily" and local.time() >= _clock(cfg.sync_at):
        return False  # the daily sync runs now: no need to remind
    return bool(repo.get_setting(conn, REMINDED_KEY) != local.date().isoformat())


def reminded(conn: sqlite3.Connection, clock: Clock) -> None:
    repo.set_setting(conn, REMINDED_KEY, clock.now().astimezone().date().isoformat(), clock)


REMINDER = (
    "You haven't synced your projects today, so their briefs may be out of date. Say "
    "“sync my projects” or press Sync on the dashboard."
)


_ASKED = re.compile(
    r"^\W*(?:(?:please|can you|could you|donna)\W+)*(?:sync|resync|refresh|update|index|reindex|"
    r"re-index|rescan|scan)(?:\s+(?:all\s+)?(?:my|the))?\s+(?:projects?|workspaces?|repos?)"
    r"(?:\s+(?:now|please|again))*\W*$",
    re.I,
)


def asked(text: str) -> bool:
    """ "Sync my projects", "refresh the projects", "index my workspaces"."""
    return bool(_ASKED.match(" ".join(text.split())))
