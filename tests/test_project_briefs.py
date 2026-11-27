"""Project briefs (ADR-097): what a project's own docs say, syncing them only when you choose,
the "you haven't synced today" reminder, and the questions a PA answers about a project."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from personal_os.config.schema import Config, ProjectsConfig
from personal_os.core.clock import SimClock, to_ms
from personal_os.projects import brief, docs, sync
from personal_os.projects.registry import add_project, load_projects
from personal_os.storage.db import open_db
from tests.conftest import T0

README = """# Shop App

[![build](https://img.shields.io/badge/x.svg)](https://ci)

A billing and stock app for a small clothing shop: sales, purchases, sizes and labels.

```sh
npm run dev
```

## Setup

Install it.
"""

PLAN = """# Build plan

## Phase 1: billing
- [x] Bills and receipts
- [ ] Sizes on the stock screen
- [ ] Barcode labels for every size

```
- not an item
```
"""

BACKLOG = """# Backlog

- Export the month's sales as a spreadsheet
  - Who: you
  - Status: open
- Dark mode
"""


def make_repo(root: Path) -> Path:
    (root / "docs").mkdir(parents=True)
    (root / "README.md").write_text(README, encoding="utf-8")
    (root / "docs" / "BUILD_PLAN.md").write_text(PLAN, encoding="utf-8")
    (root / "src.py").write_text("print('not a doc')", encoding="utf-8")
    (root / "notes.md").write_text("# not named like a doc", encoding="utf-8")
    return root


# --- reading the docs ---------------------------------------------------------------------------


def test_only_files_named_like_docs_are_read_about_files_first(tmp_path: Path):
    root = make_repo(tmp_path / "shop")
    (root / "BACKLOG.md").write_text(BACKLOG, encoding="utf-8")
    names = [f.relative_to(root).as_posix() for f in docs.find(root)]
    assert names == ["README.md", "BACKLOG.md", "docs/BUILD_PLAN.md"]


def test_the_about_outline_skips_badges_and_code():
    out = docs.about_outline(README)
    assert out.startswith("Shop App")
    assert "clothing shop" in out
    assert "shields.io" not in out and "npm run dev" not in out


def test_the_plan_outline_keeps_headings_and_marks_boxes():
    out = docs.plan_outline(PLAN)
    assert "## Phase 1: billing" in out
    assert "- [done] Bills and receipts" in out
    assert "- [open] Sizes on the stock screen" in out
    assert "not an item" not in out


def test_open_items_are_unticked_boxes_first(tmp_path: Path):
    d = docs.read(make_repo(tmp_path / "shop"))
    assert docs.open_items(d) == ["Sizes on the stock screen", "Barcode labels for every size"]
    assert docs.about(d).startswith("A billing and stock app")


def test_without_boxes_a_backlogs_tasks_are_next_but_not_their_fields(tmp_path: Path):
    root = tmp_path / "b"
    root.mkdir()
    (root / "BACKLOG.md").write_text(BACKLOG, encoding="utf-8")
    assert docs.open_items(docs.read(root)) == ["Export the month's sales as a spreadsheet"]


def test_a_plan_without_boxes_or_backlog_says_nothing_is_next(tmp_path: Path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "PLAN.md").write_text("# Plan\n\n## Phase 1\n- Make the thing work well\n", "utf-8")
    assert docs.open_items(docs.read(root)) == []


def test_store_keeps_changes_only_and_drops_files_that_are_gone(home: Path, tmp_path: Path):
    conn = open_db(home / "d.db")
    clock = SimClock(T0)
    root = make_repo(tmp_path / "shop")
    pid = add_project(conn, clock, "shop-app", [str(root)], []).id
    assert docs.store(conn, pid, docs.read(root), clock) == 2
    assert docs.store(conn, pid, docs.read(root), clock) == 0  # nothing changed
    (root / "docs" / "BUILD_PLAN.md").write_text(PLAN + "- [ ] Returns\n", encoding="utf-8")
    assert docs.store(conn, pid, docs.read(root), clock) == 1
    (root / "docs" / "BUILD_PLAN.md").unlink()
    assert docs.store(conn, pid, docs.read(root), clock) == 1
    assert [d.path for d in docs.load(conn, pid)] == ["README.md"]


# --- syncing, only when you choose --------------------------------------------------------------


def test_sync_reads_every_project_and_clears_the_reminder(home: Path, config: Config,
                                                          tmp_path: Path):  # fmt: skip
    conn = open_db(home / "d.db")
    clock = SimClock(T0)
    add_project(conn, clock, "shop-app", [str(make_repo(tmp_path / "shop"))], [])
    add_project(conn, clock, "gone", [str(tmp_path / "missing")], [])
    alerts = config.runtime_dir / "alerts"
    alerts.mkdir(parents=True, exist_ok=True)
    (alerts / "sync-2026-11-02.json").write_text("{}", encoding="utf-8")
    (alerts / "other.json").write_text("{}", encoding="utf-8")
    report = sync.sync(conn, clock, config.runtime_dir)
    assert (report.projects, report.docs_changed) == (1, 2)
    assert report.said().startswith("Synced 1 project: 2 docs changed")
    assert sync.last(conn) == T0 and sync.synced_today(conn, T0)
    assert not (alerts / "sync-2026-11-02.json").exists() and (alerts / "other.json").exists()
    assert "nothing changed" in sync.sync(conn, clock).said()


def test_nothing_syncs_by_itself_unless_you_chose_daily(home: Path):
    conn = open_db(home / "d.db")
    at_ten = T0 + timedelta(hours=1)
    assert ProjectsConfig().sync == "manual"
    assert not sync.due(conn, ProjectsConfig(), at_ten)
    daily = ProjectsConfig(sync="daily", sync_at="09:30")
    assert not sync.due(conn, daily, T0)  # 09:00, before its time
    assert sync.due(conn, daily, at_ten)
    sync.repo.set_setting(conn, sync.LAST_KEY, at_ten.isoformat(), SimClock(at_ten))
    assert not sync.due(conn, daily, at_ten + timedelta(hours=1))  # once a day


def test_the_reminder_shows_once_a_day_after_its_time_if_not_synced(home: Path):
    conn = open_db(home / "d.db")
    cfg = ProjectsConfig(remind_after="11:00")
    morning, noon = T0, T0 + timedelta(hours=3)
    assert not sync.remind_due(conn, cfg, morning)
    assert sync.remind_due(conn, cfg, noon)
    sync.reminded(conn, SimClock(noon))
    assert not sync.remind_due(conn, cfg, noon + timedelta(hours=1))
    assert sync.remind_due(conn, cfg, noon + timedelta(days=1))  # a new day
    assert not sync.remind_due(conn, ProjectsConfig(remind=False), noon + timedelta(days=1))
    daily = ProjectsConfig(sync="daily", sync_at="10:00", remind_after="11:00")
    assert not sync.remind_due(conn, daily, noon + timedelta(days=1))  # the daily sync runs


@pytest.mark.parametrize("said", ["sync my projects", "Donna, refresh the projects please",
                                  "index my workspaces", "rescan all my repos", "sync projects"])  # fmt: skip
def test_asking_to_sync(said: str):
    assert sync.asked(said)


@pytest.mark.parametrize("said", ["sync my phone", "what are my projects", "sync"])
def test_not_asking_to_sync(said: str):
    assert not sync.asked(said)


# --- the brief ---------------------------------------------------------------------------------


def shop(home: Path, tmp_path: Path) -> tuple[object, SimClock, str]:
    conn = open_db(home / "d.db")
    clock = SimClock(T0 + timedelta(hours=5))
    root = make_repo(tmp_path / "shop")
    pid = add_project(conn, clock, "shop-app", [str(root)], []).id
    conn.execute("UPDATE projects SET remotes = ? WHERE id = ?",
                 (json.dumps(["github.com/kesi-an/billin"]), pid))  # fmt: skip
    conn.commit()
    sync.sync(conn, clock)
    for minute, source, typ, payload in [
        (30, "git", "commit", {"message": "Sizes on the stock screen\n\nand labels"}),
        (40, "fs", "change", {"path": str(root / "src.py")}),
    ]:
        ms = to_ms(T0 + timedelta(minutes=minute))
        conn.execute(
            "INSERT INTO events (id, source, type, ts_start, ts_end, project_id, "
            "project_confidence, privacy_class, retention, observer_version, payload, "
            "inserted_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 0.95, 'normal', 'standard', "
            "'t', ?, ?, ?)",
            (f"e{minute}", source, typ, ms, ms, pid, json.dumps(payload), ms, ms),
        )
    conn.commit()
    return conn, clock, pid


def test_a_brief_says_what_it_is_where_it_lives_and_whats_next(home: Path, tmp_path: Path):
    conn, clock, _pid = shop(home, tmp_path)
    now = clock.now()
    reply, details = brief.answer(conn, "what is shop-app", now)  # type: ignore[misc,arg-type]
    assert reply.startswith("shop-app: A billing and stock app for a small clothing shop")
    assert "https://github.com/kesi-an/billin" in reply
    assert "Last worked on: today at 09:40 (Sizes on the stock screen)" in details
    assert "From its docs: README.md, docs/BUILD_PLAN.md" in details
    link, _ = brief.answer(conn, "github link for shop app", now)  # type: ignore[misc,arg-type]
    assert link == "shop-app is on GitHub at https://github.com/kesi-an/billin."
    nxt, _ = brief.answer(conn, "what's next on shop-app?", now)  # type: ignore[misc,arg-type]
    assert nxt == "Next on shop-app: Sizes on the stock screen; Barcode labels for every size."
    status, _ = brief.answer(conn, "catch me up on shop-app", now)  # type: ignore[misc,arg-type]
    assert status.startswith("You last worked on shop-app today at 09:40: Sizes on the stock")
    last, _ = brief.answer(conn, "what did I last work on", now)  # type: ignore[misc,arg-type]
    assert last.startswith("You last worked on shop-app")


@pytest.mark.parametrize("said", ["what's the weather", "what is the time",
                                  "tell me about yourself", "what's next"])  # fmt: skip
def test_other_questions_are_not_project_questions(said: str, home: Path, tmp_path: Path):
    conn, clock, _pid = shop(home, tmp_path)
    assert brief.answer(conn, said, clock.now()) is None  # type: ignore[arg-type]


def test_a_project_without_docs_or_remote_says_so(home: Path):
    conn = open_db(home / "d.db")
    clock = SimClock(T0)
    add_project(conn, clock, "chordus", [], [])
    p = next(p for p in load_projects(conn) if p.id == "chordus")
    b = brief.build(conn, p)
    assert "no remote" in b.said("link", T0)
    assert "sync your projects" in b.said("about", T0)
    assert "I don't know what's next on chordus" in b.said("next", T0)


def test_the_agent_answers_project_questions_and_syncs_without_the_model(
    home: Path, config: Config, tmp_path: Path
):
    from personal_os.actions import agent
    from personal_os.llm.fake import FakeProvider
    from tests.test_actions import Env

    env = Env(home, config)
    add_project(env.conn, env.clock, "shop-app", [str(make_repo(tmp_path / "shop"))], [])

    def no_model(*_a: object) -> object:
        raise AssertionError("the model was asked")

    r = agent.chat_turn("sync my projects", env.ex, FakeProvider(no_model), source="chat")
    assert r.reply.startswith("Synced 1 project")
    r = agent.chat_turn("what's next on shop-app", env.ex, FakeProvider(no_model), source="chat")
    assert r.reply.startswith("Next on shop-app: Sizes on the stock screen")
    assert "shop-app" in r.details


def test_the_description_is_words_not_markdown(tmp_path: Path):
    root = tmp_path / "s"
    root.mkdir()
    (root / "README.md").write_text(
        "# Shop\n\nOffline billing. The plan is in [`docs/PLAN.md`](docs/PLAN.md). "
        "**This is build 0.5.**\n",
        encoding="utf-8",
    )
    about = docs.about(docs.read(root))
    assert about == "Offline billing. The plan is in docs/PLAN.md. This is build 0.5."
