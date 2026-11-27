"""Donna on your phone (ADR-097): "get ready for work" by rules, and the Telegram bridge: only
your paired chat, nothing done late, the digest pushed once a slot, the token never leaked."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from personal_os.actions.desktop import WindowInfo
from personal_os.config.schema import Config, TelegramConfig
from personal_os.core import modes, ready
from personal_os.core.clock import SimClock
from personal_os.integrations import telegram
from personal_os.storage.db import open_db
from tests.conftest import T0

PY = sys.executable

# --- getting ready for work ---------------------------------------------------------------------


@pytest.mark.parametrize("said", [
    "activate work mode", "Donna, activate work mode, I'll be on the desk in 5 mins",
    "get ready for work", "get my setup ready for work", "i'll be at the desk in 10",
    "I'm heading to my desk", "prep my workspace", "turn on work mode please",
])  # fmt: skip
def test_asking_to_get_ready(said: str):
    assert ready.asked(said)


@pytest.mark.parametrize("said", ["switch to work mode", "what is work mode",
                                  "i'm at my desk", "work on shop-app"])  # fmt: skip
def test_not_asking_to_get_ready(said: str):
    assert not ready.asked(said)


def env_with_apps(home: Path, config: Config) -> Any:
    from tests.test_actions import Env

    env = Env(home, config)
    actions = env.config.actions.model_copy(update={"apps": {"claude": [PY], "brave": [PY]}})
    env.config = env.config.model_copy(update={"actions": actions})
    env.ex.config = env.config
    return env


def test_get_ready_sets_work_mode_opens_apps_and_loads_the_model(home: Path, config: Config):
    from personal_os.llm.fake import FakeProvider

    env = env_with_apps(home, config)
    env.desktop.open_windows = [WindowInfo(1, "Brave", "normal", "brave.exe")]
    provider = FakeProvider(lambda *_a: {})
    env.ex.provider = provider
    said = ready.get_ready(env.ex, background=False)
    assert modes.current(env.config.runtime_dir) == "work"
    launched = [c for c in env.desktop.calls if c[0] == "launch"]
    assert len(launched) == 1  # Claude; Brave was open already
    assert said.startswith("Work mode is on. Opened Claude. Brave was open already.")
    assert "loading onto the GPU" in said
    assert ("warm", "60m") in provider.calls


def test_the_agent_gets_ready_without_the_model(home: Path, config: Config):
    from personal_os.actions import agent
    from personal_os.llm.fake import FakeProvider

    env = env_with_apps(home, config)

    def no_model(*_a: object) -> object:
        raise AssertionError("the model was asked")

    r = agent.chat_turn("activate work mode, I'll be at the desk in 5", env.ex,
                        FakeProvider(no_model), source="telegram")  # fmt: skip
    assert r.reply.startswith("Work mode is on. Opened Claude and Brave.")
    assert "got work ready by rules (no model)" in r.trace


# --- the bridge ----------------------------------------------------------------------------------


class FakeApi:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.queue: list[dict[str, Any]] = []
        self.offsets: list[int] = []

    def me(self) -> dict[str, Any]:
        return {"username": "donna_bot"}

    def updates(self, offset: int, timeout: int) -> list[dict[str, Any]]:
        self.offsets.append(offset)
        out, self.queue = [u for u in self.queue if u["update_id"] >= offset], []
        return out

    def send(self, chat_id: int, text: str) -> None:
        self.sent.append((chat_id, text))


ME, STRANGER = 111, 999


class Rig:
    def __init__(self, home: Path, config: Config) -> None:
        self.db = home / "t.db"
        open_db(self.db).close()
        self.clock = SimClock(T0)
        self.api = FakeApi()
        self.turns: list[str] = []
        self.readies = 0
        tg = TelegramConfig(enabled=True, push=True, push_at=["08:30", "21:00"])
        self.cfg = config.model_copy(update={"telegram": tg})
        self.bridge = telegram.Bridge(self.cfg, self.clock, self.api, lambda: open_db(self.db),
                                      self.turn, self.ready)  # fmt: skip
        self.n = 0

    def turn(self, text: str) -> tuple[str, str]:
        self.turns.append(text)
        return f"you said {text}", "the details"

    def ready(self) -> str:
        self.readies += 1
        return "Work mode is on."

    def say(self, text: str, chat: int = ME, ago: timedelta = timedelta(0)) -> list[str]:
        self.n += 1
        at = int((self.clock.now() - ago).timestamp())
        self.api.queue.append({"update_id": self.n, "message": {"chat": {"id": chat},
                               "text": text, "date": at}})  # fmt: skip
        before = len(self.api.sent)
        self.bridge.poll(timeout=0)
        return [t for _c, t in self.api.sent[before:]]

    def pair(self) -> None:
        code = telegram.new_pair_code(open_db(self.db), self.clock)
        assert self.say(f"/start {code}")[0].startswith("Paired")


def test_nobody_is_answered_until_your_chat_is_paired(home: Path, config: Config):
    rig = Rig(home, config)
    assert rig.say("hello") == []  # not paired: silence
    code = telegram.new_pair_code(open_db(rig.db), rig.clock)
    assert rig.say("/pair 000000" if code != "000000" else "/pair 111111") == []
    assert rig.say(f"/pair {code}")[0].startswith("Paired: I'll answer you here")
    assert telegram.paired_chat(open_db(rig.db)) == ME
    assert rig.say(f"/pair {code}", chat=STRANGER) == []  # the code is used up
    assert rig.say("hello", chat=STRANGER) == [] and rig.turns == []
    assert rig.say("hello") == ["you said hello\n\nthe details"]


def test_a_pairing_code_expires(home: Path, config: Config):
    rig = Rig(home, config)
    code = telegram.new_pair_code(open_db(rig.db), rig.clock)
    rig.clock.advance(11 * 60)
    assert rig.say(f"/start {code}") == []
    assert telegram.paired_chat(open_db(rig.db)) is None


def test_commands_and_nothing_done_late(home: Path, config: Config):
    rig = Rig(home, config)
    rig.pair()
    assert "/brief" in rig.say("/help")[0]
    assert rig.say("/ready") == ["Work mode is on."] and rig.readies == 1
    late = rig.say("activate work mode", ago=timedelta(hours=2))[0]
    assert "while your PC was off or asleep" in late and rig.turns == []
    assert rig.say("/ready", ago=timedelta(hours=2))[0].startswith("This came at")
    assert rig.readies == 1
    assert rig.say("/unpair")[0].startswith("Unpaired")
    assert rig.say("hello") == []


def test_each_update_is_read_once(home: Path, config: Config):
    rig = Rig(home, config)
    rig.pair()
    rig.say("one")
    rig.say("two")
    assert rig.api.offsets[-1] == rig.n  # it asks only for what came after
    assert rig.turns == ["one", "two"]


def test_the_digest_is_pushed_once_a_slot_and_only_when_on(home: Path, config: Config,
                                                           monkeypatch: pytest.MonkeyPatch):  # fmt: skip
    monkeypatch.setattr(telegram, "digest", lambda *_a: "Good morning. The digest.")
    rig = Rig(home, config)
    rig.pair()
    rig.bridge.clock = SimClock(T0.replace(hour=8, minute=0))
    assert not rig.bridge.push()  # before 08:30
    rig.bridge.clock = SimClock(T0.replace(hour=9, minute=10))
    assert rig.bridge.push() and rig.api.sent[-1] == (ME, "Good morning. The digest.")
    assert not rig.bridge.push()  # once
    rig.bridge.clock = SimClock(T0.replace(hour=12, minute=0))
    assert not rig.bridge.push()  # more than 3 hours late: skipped
    rig.bridge.clock = SimClock(T0.replace(hour=21, minute=5))
    assert rig.bridge.push()
    off = rig.cfg.model_copy(update={"telegram": TelegramConfig(enabled=True, push=False)})
    assert telegram.push_due(open_db(rig.db), off, T0.replace(hour=21, minute=6)) is None


def test_the_digest_has_the_briefing_and_the_last_day(home: Path, config: Config):
    conn = open_db(home / "d.db")
    text = telegram.digest(conn, config, SimClock(T0))
    assert text.startswith("Good morning.")
    assert "Last 24 hours: Nothing was recorded" in text


def test_long_messages_are_split_under_the_limit():
    parts = telegram.chunks("\n".join(["x" * 100] * 100), size=1000)
    assert len(parts) > 1 and all(len(p) <= 1000 for p in parts)
    assert telegram.chunks("") == ["…"]


def test_errors_never_carry_the_token():
    tok = "123456789:" + "A" * 35
    assert telegram.looks_like_token(tok) and not telegram.looks_like_token("hello")
    api = telegram.HttpApi(tok)

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"can't reach {request.url}", request=request)

    api._client = httpx.Client(transport=httpx.MockTransport(fail))
    with pytest.raises(telegram.TelegramError) as caught:
        api.me()
    assert tok not in str(caught.value) and caught.value.__cause__ is None

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    api._client = httpx.Client(transport=httpx.MockTransport(refuse))
    with pytest.raises(telegram.TelegramError, match="Unauthorized"):
        api.me()


def test_a_message_without_text_is_skipped():
    assert (
        telegram._message({"update_id": 1, "message": {"chat": {"id": 1}, "sticker": {}}}) is None
    )
    m = telegram._message({"update_id": 1, "message": {"chat": {"id": 5}, "text": "hi",
                                                       "date": 1_700_000_000}})  # fmt: skip
    assert m is not None and m.chat_id == 5 and m.at == datetime.fromtimestamp(1_700_000_000, UTC)


def test_the_voice_router_leaves_activate_work_mode_to_the_ready_rule():
    from personal_os.voice.router import _system

    assert _system("activate work mode", None) is None
    switched = _system("switch to work mode", None)
    assert switched is not None and switched.calls == [("set_mode", {"mode": "work"})]
