"""A project as a PA would tell you about it: what it is, where it lives on GitHub, what you last
did, where it stands and what's next. Built by rules from what's already stored, so it's instant
and the same every time:

    what it is       the project's own README / CLAUDE.md / AGENTS.md (projects/docs.py), else
                     the project note's goal
    GitHub           the repo's remote
    last worked on   its latest record placed by a strong signal (a file, a commit), and the
                     latest commit's message
    where it stands  the project note (context/rollups.py): in progress, blockers
    what's next      the note's next steps (it reads the plan), then unticked plan items or the
                     backlog, then your open to-dos

Questions it answers ("what is shop-app", "catch me up on chordus", "what's next on personal
os", "github link for roamies", "what did I last work on") are recognised by `question`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from personal_os.core.clock import from_ms
from personal_os.projects import docs
from personal_os.projects.registry import NONE_PROJECT, Project, load_projects

Kind = Literal["about", "status", "next", "link"]
SURE = 0.8


@dataclass
class Brief:
    project: Project
    about: str = ""
    github: str = ""
    last_at: datetime | None = None
    last_what: str = ""
    in_progress: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    todos: list[str] = field(default_factory=list)
    doc_names: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.project.name or self.project.id

    def when(self, now: datetime) -> str:
        if self.last_at is None:
            return "not recently"
        days = (now.astimezone().date() - self.last_at.astimezone().date()).days
        at = self.last_at.astimezone()
        if days == 0:
            return f"today at {at:%H:%M}"
        if days == 1:
            return f"yesterday at {at:%H:%M}"
        if days < 7:
            return f"on {at:%A}"
        return f"on {at:%d %b}"

    def said(self, kind: Kind, now: datetime) -> str:
        """The spoken answer: short, the whole brief is `details`."""
        if kind == "link":
            if self.github:
                return f"{self.name} is on GitHub at {self.github}."
            return f"I don't know a GitHub link for {self.name}: its repo has no remote."
        if kind == "about":
            what = (
                self.about
                or "I don't have a description of it yet (sync your projects to read its docs)"
            )
            where = f" It's on GitHub at {self.github}." if self.github else ""
            return f"{self.name}: {_sentence(what)}{where}"
        if kind == "next":
            steps = self.next_steps or self.todos
            if not steps:
                return (f"I don't know what's next on {self.name}: no plan items, backlog or "
                        "to-dos yet.")  # fmt: skip
            return f"Next on {self.name}: " + "; ".join(_short(s) for s in steps[:3]) + "."
        parts = [f"You last worked on {self.name} {self.when(now)}"
                 + (f": {_short(self.last_what)}." if self.last_what else ".")]  # fmt: skip
        if self.in_progress:
            parts.append("In progress: " + "; ".join(_short(s) for s in self.in_progress[:2]) + ".")
        if self.blockers:
            parts.append("Blocked on: " + _short(self.blockers[0]) + ".")
        steps = self.next_steps or self.todos
        if steps:
            parts.append("Next: " + "; ".join(_short(s) for s in steps[:2]) + ".")
        return " ".join(parts)

    def details(self, now: datetime) -> str:
        """Everything, for the screen."""
        out = [f"{self.name}"]
        if self.about:
            out.append(self.about)
        if self.github:
            out.append(f"GitHub: {self.github}")
        out.append(f"Last worked on: {self.when(now)}"
                   + (f" ({self.last_what})" if self.last_what else ""))  # fmt: skip
        for title, items in (("In progress", self.in_progress), ("Blocked on", self.blockers),
                             ("Next", self.next_steps), ("Your to-dos", self.todos)):  # fmt: skip
            if items:
                out.append(f"{title}:\n" + "\n".join(f"- {i}" for i in items))
        if self.doc_names:
            out.append("From its docs: " + ", ".join(self.doc_names))
        return "\n".join(out)


def _sentence(text: str) -> str:
    t = " ".join(text.split())
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)  # markdown links: the words only
    t = re.sub(r"[*_`]", "", t)
    first = re.split(r"(?<=[.!?])\s", t, maxsplit=1)[0]
    return first if first.endswith((".", "!", "?")) else first + "."


def _short(text: str, n: int = 110) -> str:
    t = " ".join(str(text).split()).rstrip(".")
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"


def _items(body: dict[str, object], key: str) -> list[str]:
    value = body.get(key) or []
    if not isinstance(value, list):
        return []
    return [str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in value if x]


def build(conn: sqlite3.Connection, project: Project) -> Brief:
    from personal_os.context import rollups
    from personal_os.projects import items

    pid = project.id
    d = docs.load(conn, pid)
    b = Brief(project, about=docs.about(d), doc_names=[x.path for x in d])
    if project.remotes:
        remote = project.remotes[0]
        b.github = remote if remote.startswith("http") else f"https://{remote}"
    row = conn.execute(
        "SELECT ts_start FROM events WHERE project_id = ? AND project_confidence >= ? "
        "AND source NOT IN ('meta', 'system', 'idle') ORDER BY ts_start DESC LIMIT 1",
        (pid, SURE),
    ).fetchone()
    if row:
        b.last_at = from_ms(int(row[0]))
    commit = conn.execute(
        "SELECT payload FROM events WHERE project_id = ? AND source = 'git' AND type = 'commit' "
        "ORDER BY ts_start DESC LIMIT 1",
        (pid,),
    ).fetchone()
    if commit:
        msg = str(json.loads(commit[0]).get("message") or "").splitlines()
        b.last_what = msg[0] if msg else ""
    note = rollups.load(conn, f"project:{pid}")
    if note is not None:
        body = note.body
        if not b.about and body.get("goal"):
            b.about = str(body["goal"])
        b.in_progress = _items(body, "in_progress")
        b.blockers = _items(body, "blockers")
        b.next_steps = _items(body, "next_steps")
    if not b.next_steps:
        b.next_steps = docs.open_items(d)
    b.todos = [t.title for t in items.items(conn, pid, ("todo",), open_only=True, limit=5)]
    return b


def latest(conn: sqlite3.Connection) -> Project | None:
    """The project you worked on last, by its latest strongly placed record."""
    row = conn.execute(
        "SELECT project_id FROM events WHERE project_confidence >= ? AND project_id IS NOT NULL "
        "AND project_id != ? AND source NOT IN ('meta', 'system', 'idle') "
        "ORDER BY ts_start DESC LIMIT 1",
        (SURE, NONE_PROJECT),
    ).fetchone()
    if row is None:
        return None
    return next((p for p in load_projects(conn) if p.id == row[0]), None)


# --- the questions -------------------------------------------------------------------------------

_P = r"(?:the\s+)?(?P<p>.+?)"
_SUFFIX = re.compile(r"\s+(?:project|app|repo|repository)$", re.I)
_ASKS: list[tuple[Kind, re.Pattern[str]]] = [
    (
        "link",
        re.compile(
            rf"^(?:what'?s\s+|what\s+is\s+|give\s+me\s+|send\s+me\s+|open\s+)?"
            rf"(?:the\s+)?(?:github|git\s*hub|repo|repository|link)\s+(?:link\s+)?"
            rf"(?:for|of|to)\s+{_P}\W*$",
            re.I,
        ),
    ),
    ("link", re.compile(rf"^(?:what'?s\s+)?{_P}'?s\s+(?:github|repo)(?:\s+link)?\W*$", re.I)),
    (
        "next",
        re.compile(
            rf"^(?:what'?s|what\s+is|what\s+are)\s+(?:the\s+)?(?:next|left|planned|"
            rf"remaining|pending)(?:\s+steps?)?\s+(?:on|for|in|with)\s+{_P}\W*$",
            re.I,
        ),
    ),
    (
        "next",
        re.compile(
            rf"^what\s+(?:should|do|can)\s+i\s+do\s+next\s+(?:on|for|in|with)\s+{_P}\W*$", re.I
        ),
    ),
    ("next", re.compile(rf"^(?:next\s+steps?|what'?s\s+planned)\s+(?:on|for)\s+{_P}\W*$", re.I)),
    (
        "status",
        re.compile(
            rf"^(?:what'?s|what\s+is|give\s+me)\s+(?:the\s+)?(?:status|update|latest|"
            rf"progress|news)\s+(?:on|of|for|with)\s+{_P}\W*$",
            re.I,
        ),
    ),
    (
        "status",
        re.compile(rf"^(?:how'?s|how\s+is)\s+{_P}\s+(?:going|coming\s+along|doing)\W*$", re.I),
    ),
    (
        "status",
        re.compile(
            rf"^(?:catch\s+me\s+up|brief\s+me|update\s+me|fill\s+me\s+in)\s+on\s+{_P}\W*$", re.I
        ),
    ),
    (
        "about",
        re.compile(
            rf"^(?:what'?s|what\s+is|tell\s+me\s+about|describe|explain)\s+{_P}"
            rf"(?:\s+about)?\W*$",
            re.I,
        ),
    ),
]
_LAST = re.compile(
    r"^(?:what\s+(?:did|was)\s+i\s+(?:last\s+)?work(?:ing)?\s+on(?:\s+last)?|"
    r"what\s+was\s+i\s+(?:last\s+)?doing|which\s+project\s+(?:was|did)\s+i\s+(?:last\s+)?"
    r"(?:on|work\s+on))(?:\s+(?:last|most\s+recently))?\W*$",
    re.I,
)


def question(text: str, projects: list[Project]) -> tuple[Kind, Project | None] | None:
    """(kind, project) for a project question; project None for "what did I last work on".
    None when it isn't one, or names no project of yours."""
    from personal_os.context.question import match_project

    t = " ".join(text.strip().split())
    if _LAST.match(t):
        return "status", None
    for kind, pattern in _ASKS:
        m = pattern.match(t)
        if not m:
            continue
        named = m["p"].strip()
        for name in dict.fromkeys((named, _SUFFIX.sub("", named))):  # "shop app" is a name too
            project = match_project(name, projects)
            if project is not None:
                return kind, project
    return None


def answer(conn: sqlite3.Connection, text: str, now: datetime) -> tuple[str, str] | None:
    """(spoken reply, details for the screen) for a project question; None otherwise."""
    hit = question(text, load_projects(conn))
    if hit is None:
        return None
    kind, project = hit
    project = project or latest(conn)
    if project is None:
        return "I haven't seen you work on a project yet.", ""
    b = build(conn, project)
    return b.said(kind, now), b.details(now)
