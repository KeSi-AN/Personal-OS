"""Donna's likely misses, found in her own voice history (evals/misses.py), and the fixes for the
first ones it found (27 Nov)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from personal_os.evals import misses

T = datetime(2026, 11, 23, 15, 43).astimezone()


def turn(min_after: float, heard: str, reply: str = "Done.", route: str = "fast",
         total_s: float = 1.0, **kw: Any) -> dict[str, Any]:  # fmt: skip
    return {"at": (T + timedelta(minutes=min_after)).isoformat(), "heard": heard, "reply": reply,
            "route": route, "total_s": total_s, **kw}  # fmt: skip


def reasons(entries: list[dict[str, Any]]) -> dict[str, list[str]]:
    return {m.heard: m.reasons for m in misses.find(entries)}


def test_the_signs_of_a_miss():
    found = reasons([
        turn(0, "brief me about the last 24 hours", "I don't have data on that.", "ask", 32),
        turn(0.5, "pause music"), turn(0.8, "pause the music"),
        turn(2, "Good music.", "Here are your to-dos...", "ask", 47, handle_s=37),
        turn(3, "huh", "Sorry, I only caught “huh”.", "asked again (one word)"),
        turn(5, "open brave", "Opening Brave."),
        turn(6, "close it", "Closing.", error="TypeError: x"),
        turn(7, "delete the folder", "I didn't hear a yes or no, so I didn't do it.", "do"),
    ])  # fmt: skip
    assert found["brief me about the last 24 hours"] == ["gave up", "slow: 32 s"]
    assert found["pause music"][0].startswith("rephrased")
    assert found["Good music."] == ["slow: 37 s"]
    assert "unheard" in found["huh"]
    assert "open brave" not in found  # nothing wrong with it
    assert found["close it"][0].startswith("error")
    assert found["delete the folder"] == ["gave up", "unanswered"]


def test_a_correction_right_after_counts():
    found = reasons(
        [turn(0, "play numb", "Playing Numb."), turn(0.3, "no, I said numb by linkin park")]
    )
    assert found["play numb"][0].startswith("rephrased")


def test_a_song_that_takes_a_while_to_load_isnt_slow():
    assert reasons([turn(0, "play white butterflies", "Playing.", "fast", 30, handle_s=8)]) == {}


def test_drafts_become_bench_cases_once(tmp_path: Path):
    import tomllib

    found = misses.find([turn(0, 'breif me "now"', "I don't have data on that.", "ask")])
    path = tmp_path / "proposed_cases.toml"
    assert misses.draft_cases(found, path) == 1
    assert misses.draft_cases(found, path) == 0  # already drafted
    case = tomllib.loads(path.read_text("utf-8"))["case"][0]
    assert case["say"] == 'breif me "now"' and "gave up" in case["from"]


def test_the_report_reads_plainly():
    text = misses.report(misses.find([turn(0, "huh", "Sorry, I only caught it.", "ask")]), T)
    assert text.startswith("1 likely miss since") and "“huh”" in text
    assert misses.report([], T).startswith("No likely misses")


# --- the first misses it found -------------------------------------------------------------


@pytest.mark.parametrize("said", ["brief me about the last 24 hours", "breif me", "brief me"])
def test_brief_me_is_the_briefing(said: str):
    from personal_os.context.route import route

    assert route(said) == "briefing"


@pytest.mark.parametrize("said", ["Good music.", "i love this song", "nice choice"])
def test_a_comment_on_the_music_is_small_talk(said: str):
    from personal_os.context.route import chat_reply, route

    assert route(said) == "chat" and chat_reply(said) == "Glad you like it."


def test_where_did_i_leave_on_is_where_you_left_off():
    from personal_os.context.question import parse_question

    assert parse_question("where did i leave on personal-os", [], T).intent == "leave_off"


@pytest.mark.parametrize(
    ("said", "song"),
    [("Please Sleepyhead by Joots.", ("Sleepyhead by Joots", "music")),
     ("please finish the report by friday", None), ("please open brave", None),
     ("please have it done by tomorrow", None)],
)  # fmt: skip
def test_play_heard_as_please(said: str, song: tuple[str, str] | None):
    from personal_os.actions.music import song_request

    assert song_request(said) == song
