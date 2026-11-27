"""What a project's own docs say: what it is (README, CLAUDE.md, AGENTS.md) and what's planned
(build plans, backlogs, roadmaps, to-do and improvement lists), as compact outlines.

Projects built with Claude Code carry these, and they say what a PA should know: what the
project is for, the phase it's in, what's next. Activity alone can't (a commit says what changed,
not what it was for). Read only when you sync projects (projects/sync.py), and only files named
like docs in the project's folder or its docs/ folder; an outline is kept, not the file.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from personal_os.core.clock import Clock, to_ms
from personal_os.storage.db import transaction

ABOUT = re.compile(r"^(readme|claude|agents|overview|about)(\.[a-z]+)?\.md$", re.I)
PLAN = re.compile(
    r"(plan|backlog|roadmap|todo|to-do|next|future|improvement|ideas|milestones?|phases?)"
    r"[\w-]*\.md$",
    re.I,
)
MAX_FILE = 400_000  # bytes: a doc bigger than this isn't a doc
ABOUT_CHARS = 900
PLAN_CHARS = 2_600
MAX_FILES = 8


@dataclass(frozen=True)
class Doc:
    path: str  # relative, with forward slashes
    kind: str  # about | plan
    outline: str
    hash: str
    modified: int  # ms


def find(root: Path) -> list[Path]:
    """Doc files in the project's folder and its docs/ folder, about-files first."""
    found: list[Path] = []
    for d in (root, root / "docs", root / "doc"):
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.is_file() and (ABOUT.match(f.name) or PLAN.search(f.name)):
                found.append(f)
    found.sort(key=lambda f: (0 if ABOUT.match(f.name) else 1, len(f.parts), f.name.lower()))
    return found[:MAX_FILES]


_SKIP = re.compile(r"^\s*(!\[|<|\[!\[|```|---\s*$|\|)")  # badges, images, html, code, tables


def about_outline(text: str) -> str:
    """The title and the opening paragraphs: what the project is."""
    lines = text.splitlines()
    out: list[str] = []
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code or _SKIP.match(line):
            continue
        t = line.strip()
        if not t:
            if out and out[-1]:
                out.append("")
            continue
        if t.startswith("#") and len(out) > 4:
            break  # the opening is over once the next section starts
        out.append(t.lstrip("# ").strip() if t.startswith("#") else t)
        if sum(len(x) for x in out) > ABOUT_CHARS:
            break
    return "\n".join(out).strip()[:ABOUT_CHARS]


_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(\[[ xX]\]\s*)?(.*)$")


def plan_outline(text: str) -> str:
    """Headings and list items, with checkboxes kept: the plan's shape and what's open."""
    out: list[str] = []
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        t = line.rstrip()
        if t.lstrip().startswith("#"):
            level = len(t.lstrip()) - len(t.lstrip().lstrip("#"))
            out.append(f"{'#' * min(level, 4)} {t.lstrip().lstrip('#').strip()}")
            continue
        m = _ITEM.match(t)
        if m:
            box = (m[1] or "").strip().lower()
            mark = "[done] " if box == "[x]" else "[open] " if box == "[ ]" else ""
            item = re.sub(r"\*\*|__|`", "", m[2]).strip()
            if item:
                out.append(f"- {mark}{item[:160]}")
    text_out = "\n".join(out)
    return text_out[:PLAN_CHARS]


def read(root: Path) -> list[Doc]:
    docs = []
    for f in find(root):
        try:
            if f.stat().st_size > MAX_FILE:
                continue
            raw = f.read_bytes()
        except OSError:
            continue
        text = raw.decode("utf-8", errors="replace")
        kind = "about" if ABOUT.match(f.name) else "plan"
        outline = about_outline(text) if kind == "about" else plan_outline(text)
        if not outline:
            continue
        docs.append(Doc(f.relative_to(root).as_posix(), kind, outline,
                        hashlib.sha256(raw).hexdigest()[:16],
                        int(f.stat().st_mtime * 1000)))  # fmt: skip
    return docs


def store(conn: sqlite3.Connection, project_id: str, docs: list[Doc], clock: Clock) -> int:
    """Keep the outlines; returns how many changed. Files no longer there are dropped."""
    have = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT path, hash FROM project_docs WHERE project_id = ?", (project_id,)
        )
    }
    now = to_ms(clock.now())
    changed = [d for d in docs if have.get(d.path) != d.hash]
    gone = set(have) - {d.path for d in docs}
    with transaction(conn):
        for d in changed:
            conn.execute(
                "INSERT INTO project_docs (project_id, path, kind, hash, outline, modified, "
                "read_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (project_id, path) "
                "DO UPDATE SET kind = excluded.kind, hash = excluded.hash, "
                "outline = excluded.outline, modified = excluded.modified, "
                "read_at = excluded.read_at",
                (project_id, d.path, d.kind, d.hash, d.outline, d.modified, now),
            )
        for path in gone:
            conn.execute(
                "DELETE FROM project_docs WHERE project_id = ? AND path = ?", (project_id, path)
            )
    return len(changed) + len(gone)


def load(conn: sqlite3.Connection, project_id: str) -> list[Doc]:
    return [
        Doc(r[0], r[1], r[2], r[3], r[4])
        for r in conn.execute(
            "SELECT path, kind, outline, hash, modified FROM project_docs WHERE project_id = ? "
            "ORDER BY kind, path",
            (project_id,),
        )
    ]


def about(docs: list[Doc]) -> str:
    """What the project is, from its README (or CLAUDE.md / AGENTS.md): the first paragraph
    after the title."""
    for name in ("readme", "claude", "agents", ""):
        for d in docs:
            if d.kind == "about" and Path(d.path).name.lower().startswith(name):
                paras = [p.strip() for p in d.outline.split("\n\n") if p.strip()]
                body = [p for p in paras[1:] if len(p) > 30] or paras
                return plain(body[0])[:400] if body else ""
    return ""


_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def plain(text: str) -> str:
    """Markdown as words: links become their text; bold, italics and code marks go."""
    t = _LINK.sub(r"\1", " ".join(text.split()))
    return re.sub(r"\*\*|__|`", "", t).strip()


_BACKLOG = re.compile(r"(backlog|todo|to-do|next|future|improvement|ideas)", re.I)


def open_items(docs: list[Doc], limit: int = 5) -> list[str]:
    """What's left to do, by the docs alone: unticked boxes in any plan, else the items of a
    backlog, to-do or ideas file. A phased build plan without boxes says nothing here: which
    phase is next depends on where you are, which the project note (rollups.py) works out from
    the plan and your recent work."""
    plans = [d for d in docs if d.kind == "plan"]
    boxes = [
        line[len("- [open] ") :]
        for d in plans
        for line in d.outline.splitlines()
        if line.startswith("- [open] ")
    ]
    if boxes:
        return boxes[:limit]
    return [
        line[2:]
        for d in plans
        if _BACKLOG.search(Path(d.path).name)
        for line in d.outline.splitlines()
        if line.startswith("- ") and not line.startswith("- [done] ") and _a_task(line[2:])
    ][:limit]


_FIELD = re.compile(r"^[\w ]{1,20}:\s*(.{0,60})$")  # "Who: you", "How:", "Status: open"


def _a_task(item: str) -> bool:
    """A backlog line that is a task, not one of a task's fields ("Who: you", "How:")."""
    return len(item) >= 12 and not _FIELD.match(item)
