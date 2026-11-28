"""The Donna app's relay (ADR-098): end-to-end encryption, the Supabase functions as the app and
the PC use them (a fake Supabase that does what relay.sql does), and the PC's round."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from personal_os.config.schema import Config
from personal_os.core.clock import SimClock
from personal_os.integrations import relay
from personal_os.storage.db import open_db
from tests.conftest import T0

SECRET = bytes(range(32))
URL = "https://abc.supabase.co"
KEY = "sb_publishable_test"


class FakeSupabase:
    """relay.sql's functions over in-memory tables; it sees only what the PC and app send."""

    def __init__(self, now: Any) -> None:
        self.snapshots: dict[tuple[str, str], tuple[str, str]] = {}
        self.messages: list[dict[str, Any]] = []
        self.now = now
        self.seen: list[str] = []  # every request body, to check nothing goes in the clear

    @staticmethod
    def channel(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["apikey"] == KEY
        fn = request.url.path.rsplit("/", 1)[-1]
        body = request.content.decode()
        self.seen.append(body)
        a = json.loads(body)
        ch = self.channel(a["p_token"])
        at = self.now().isoformat()
        if fn == "relay_put":
            self.snapshots[(ch, a["p_kind"])] = (a["p_body"], at)
            return httpx.Response(204)
        if fn == "relay_get":
            rows = [{"kind": k, "body": b, "updated_at": t}
                    for (c, k), (b, t) in self.snapshots.items() if c == ch]  # fmt: skip
            return httpx.Response(200, json=rows)
        if fn == "relay_send":
            mid = len(self.messages) + 1
            self.messages.append({"id": mid, "channel": ch, "direction": a["p_direction"],
                                  "body": a["p_body"], "created_at": at})  # fmt: skip
            return httpx.Response(200, json=mid)
        if fn == "relay_read":
            rows = [{"id": m["id"], "body": m["body"], "created_at": m["created_at"]}
                    for m in self.messages if m["channel"] == ch
                    and m["direction"] == a["p_direction"] and m["id"] > a["p_after"]]  # fmt: skip
            return httpx.Response(200, json=rows)
        if fn == "relay_forget":
            self.snapshots = {k: v for k, v in self.snapshots.items() if k[0] != ch}
            self.messages = [m for m in self.messages if m["channel"] != ch]
            return httpx.Response(204)
        return httpx.Response(404, json={"message": "Could not find the function"})


def api_for(server: FakeSupabase, secret: bytes = SECRET) -> relay.Api:
    return relay.Api(
        relay.Link(URL, KEY, secret), httpx.Client(transport=httpx.MockTransport(server))
    )


# --- keys and sealing ---------------------------------------------------------------------------


def test_sealed_text_opens_only_with_the_key_and_for_its_kind():
    key = relay.key_of(SECRET)
    body = relay.seal(key, "digest", {"title": "Good morning", "n": 1})
    assert relay.unseal(key, "digest", body) == {"title": "Good morning", "n": 1}
    assert "Good morning" not in body and "Good morning" not in base64.b64decode(body).decode(
        "latin-1"
    )
    with pytest.raises(relay.RelayError):
        relay.unseal(relay.key_of(b"x" * 32), "digest", body)  # another key
    with pytest.raises(relay.RelayError):
        relay.unseal(key, "projects", body)  # moved to another kind
    assert relay.seal(key, "digest", {}) != relay.seal(key, "digest", {})  # a fresh nonce each


def test_the_token_and_key_are_different_and_the_pairing_holds_the_secret():
    link = relay.Link(URL, KEY, SECRET)
    assert link.token != link.aes.hex() and len(link.token) == 64
    p = json.loads(link.pairing())
    assert (p["v"], p["url"], p["key"]) == (1, URL, KEY)
    assert base64.b64decode(p["secret"]) == SECRET


def test_the_url_must_be_https():
    assert relay.normal_url(" https://abc.supabase.co/ ") == URL
    assert relay.normal_url("https://abc.supabase.co/rest/v1/") == URL  # as Supabase shows it
    with pytest.raises(ValueError):
        relay.normal_url("http://abc.supabase.co")


def test_write_the_cross_language_vector():
    """The app's own test (mobile/test/relay_test.dart) opens this, so both sides agree."""
    key = relay.key_of(SECRET)
    vector = {"secret": base64.b64encode(SECRET).decode(), "token": relay.token_of(SECRET),
              "aad": "to_phone", "plain": {"text": "Work mode is on. ✓", "re": 7},
              "body": relay.seal(key, "to_phone", {"text": "Work mode is on. ✓", "re": 7})}  # fmt: skip
    out = Path(__file__).parents[1] / "mobile" / "test" / "fixtures" / "relay_vector.json"
    if out.parent.exists():
        if out.exists():  # keep the committed one; just check it still opens
            old = json.loads(out.read_text("utf-8"))
            assert old["token"] == vector["token"]
            assert relay.unseal(key, old["aad"], old["body"]) == old["plain"]
        else:
            out.write_text(json.dumps(vector, ensure_ascii=False, indent=2), "utf-8")


# --- Supabase ------------------------------------------------------------------------------------


def test_supabase_sees_ciphertext_and_a_hashed_channel_only():
    server = FakeSupabase(lambda: T0)
    api = api_for(server)
    api.put("digest", {"title": "Secret project Falcon"})
    api.send("to_pc", {"kind": "chat", "text": "what's next on Falcon"})
    assert api.get()["digest"][0] == {"title": "Secret project Falcon"}
    assert all("Falcon" not in s for s in server.seen)
    assert all(relay.key_of(SECRET).hex() not in s for s in server.seen)
    assert {c for c, _k in server.snapshots} == {FakeSupabase.channel(relay.token_of(SECRET))}
    assert api_for(server, b"y" * 32).get() == {}  # another pairing sees nothing


def test_errors_say_what_to_do_and_never_carry_the_secret():
    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Could not find the function public.relay_get"})

    api = relay.Api(
        relay.Link(URL, KEY, SECRET), httpx.Client(transport=httpx.MockTransport(missing))
    )
    with pytest.raises(relay.RelayError, match=r"run relay[.]sql"):
        api.get()

    def wrong_address(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    api = relay.Api(
        relay.Link(URL, KEY, SECRET), httpx.Client(transport=httpx.MockTransport(wrong_address))
    )
    with pytest.raises(relay.RelayError, match="check the Project URL"):
        api.get()

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"no route to {request.content!r}", request=request)

    api = relay.Api(relay.Link(URL, KEY, SECRET), httpx.Client(transport=httpx.MockTransport(down)))
    with pytest.raises(relay.RelayError) as caught:
        api.get()
    assert relay.token_of(SECRET) not in str(caught.value) and caught.value.__cause__ is None


def test_an_older_anon_key_also_goes_as_a_bearer():
    got: list[httpx.Headers] = []

    def server(request: httpx.Request) -> httpx.Response:
        got.append(request.headers)
        return httpx.Response(200, json=[])

    api = relay.Api(relay.Link(URL, "eyJhbGciOi.jwt", SECRET),
                    httpx.Client(transport=httpx.MockTransport(server)))  # fmt: skip
    api.get()
    assert got[0]["authorization"] == "Bearer eyJhbGciOi.jwt"


# --- the PC's round ------------------------------------------------------------------------------


class Rig:
    def __init__(self, home: Path, config: Config) -> None:
        self.db = home / "r.db"
        open_db(self.db).close()
        self.clock = SimClock(T0)
        self.server = FakeSupabase(self.clock.now)
        self.api = api_for(self.server)
        self.turns: list[str] = []
        self.bridge = relay.Bridge(config, self.clock, self.api, lambda: open_db(self.db),
                                   self.turn, lambda: "Work mode is on.")  # fmt: skip

    def turn(self, text: str) -> tuple[str, str]:
        self.turns.append(text)
        return f"you said {text}", "details"

    def replies(self) -> list[dict[str, Any]]:
        return [m for _i, m, _t in self.api.read("to_phone", 0)]


def test_a_round_sends_the_status_and_the_copies_once(home: Path, config: Config):
    rig = Rig(home, config)
    rig.bridge.tick()
    got = rig.api.get()
    assert set(got) == {"status", "digest", "projects", "plans"}
    assert got["status"][0]["mode"] in ("work", "chill", "gaming")
    assert got["digest"][0]["last24"].startswith("Nothing was recorded")
    assert rig.bridge.push() == 0  # nothing changed: nothing sent again
    assert rig.bridge.push(force=True) == 3


def test_the_app_chats_gets_ready_and_refreshes(home: Path, config: Config):
    rig = Rig(home, config)
    rig.api.send("to_pc", {"kind": "chat", "text": "what's next on shop-app"})
    rig.api.send("to_pc", {"kind": "ready"})
    rig.api.send("to_pc", {"kind": "refresh"})
    assert rig.bridge.tick() == 3
    r = rig.replies()
    assert r[0]["text"] == "you said what's next on shop-app" and r[0]["re"] == 1
    assert r[1]["text"] == "Work mode is on." and r[2]["silent"]
    assert rig.bridge.tick() == 0 and rig.turns == ["what's next on shop-app"]  # read once


def test_a_request_that_waited_while_the_pc_was_off_is_not_done_late(home: Path, config: Config):
    rig = Rig(home, config)
    rig.api.send("to_pc", {"kind": "ready"})
    rig.clock.advance(2 * 3600)
    rig.bridge.tick()
    late = rig.replies()[0]
    assert late["late"] and "while your PC was off or asleep" in late["text"]


def test_unknown_requests_and_messages_that_dont_open_are_handled(home: Path, config: Config):
    rig = Rig(home, config)
    rig.api.send("to_pc", {"kind": "teleport"})
    rig.server.messages.append({"id": 2, "channel": FakeSupabase.channel(relay.token_of(SECRET)),
                                "direction": "to_pc", "body": "bm90IG91cnM=",
                                "created_at": T0.isoformat()})  # fmt: skip
    assert rig.bridge.tick() == 1
    assert "newer than Personal OS" in rig.replies()[0]["text"]


def test_server_times_without_a_zone_are_utc(home: Path, config: Config):
    rig = Rig(home, config)
    created = (T0.astimezone(UTC) - timedelta(minutes=1)).replace(tzinfo=None).isoformat()
    reply = rig.bridge.handle({"kind": "ready"}, created)
    assert reply == {"text": "Work mode is on."}
    assert datetime.fromisoformat(created).tzinfo is None


# --- the dashboard -------------------------------------------------------------------------------


def test_the_pairing_page_is_on_the_pc_only(home: Path, config: Config,
                                            monkeypatch: pytest.MonkeyPatch):  # fmt: skip
    from tests.test_web import Site

    monkeypatch.setattr(relay, "load_link", lambda: relay.Link(URL, KEY, SECRET))
    site = Site(home, config)
    site.login()
    page = site.client.get("/relay/pair").text
    assert "<svg" in page and "Pair the Donna app" in page
    assert "Pair the Donna app" in site.client.get("/settings").text
    from fastapi.testclient import TestClient

    from personal_os.web.app import create_app

    phone = TestClient(create_app(site.state, lan=True), base_url="http://192.168.1.20:47822")
    assert phone.get("/relay/pair").status_code in (401, 403)


# --- the app's taps (integrations/remote.py) ---------------------------------------------------


def remote_env(home: Path, config: Config) -> Any:
    from tests.test_actions import Env

    return Env(home, config)


def tap(env: Any, action: str, **args: Any) -> dict[str, Any]:
    from personal_os.integrations import remote

    return remote.do(action, args, executor=env.ex, conn=env.conn, clock=env.clock,
                     ready=lambda: "Work mode is on.")  # fmt: skip


def test_taps_switch_modes_take_breaks_and_pause_capture(home: Path, config: Config):
    from personal_os.core import modes, nudge, pause
    from personal_os.integrations import remote
    from personal_os.voice import rest

    env = remote_env(home, config)
    rt = env.config.runtime_dir
    assert tap(env, "set_mode", mode="gaming")["ok"] and modes.current(rt) == "gaming"
    r = tap(env, "break", minutes=15)
    assert r["ok"] and r["text"].startswith("Break till") and rest.resting(rt)
    assert not nudge.due(rt, env.clock.now() + timedelta(minutes=10))
    assert tap(env, "end_rest")["ok"] and not rest.resting(rt)
    assert tap(env, "pause_capture", minutes=30)["text"] == "Capture paused for 30 minutes."
    assert pause.is_paused(env.conn, env.clock)
    st = remote.state(env.config, env.conn, env.clock)
    assert st["mode"] == "gaming" and st["capture_paused"]
    assert tap(env, "resume_capture")["ok"] and not pause.is_paused(env.conn, env.clock)
    assert tap(env, "ready")["text"] == "Work mode is on."


def test_taps_add_reminders_and_todos_through_the_executor(home: Path, config: Config):
    from personal_os.actions import reminders

    env = remote_env(home, config)
    assert tap(env, "set_reminder", text="call mum", minutes=30)["ok"]
    assert [r.text for r in reminders.pending(env.conn)] == ["call mum"]
    assert tap(env, "todo_add", text="test printers", sneaky="x")["ok"]  # unknown args dropped
    assert tap(env, "cancel_reminder", which="mum")["ok"] and reminders.pending(env.conn) == []
    logged = env.conn.execute(
        "SELECT COUNT(DISTINCT action_id) FROM action_audit WHERE tool = 'set_reminder'"
    ).fetchone()
    assert logged[0] == 1  # logged like any action


def test_only_listed_actions_run_and_nothing_that_needs_a_yes(home: Path, config: Config):
    from personal_os.integrations import remote

    env = remote_env(home, config)
    for action in ("delete_path", "run_command", "run_shell", "git_commit", "browser_act"):
        assert not remote.allowed(action)
        assert tap(env, action)["ok"] is False
    env.ex.confirmer = lambda _p: False
    env.ex.config = env.config.model_copy(update={"actions": env.config.actions.model_copy(
        update={"confirm_tools": ["lock_screen"]})})  # fmt: skip
    r = tap(env, "lock_screen")
    assert r == {"ok": False, "text": "That needs your yes at the PC."}


def test_a_tap_through_the_relay_sends_the_new_status_at_once(home: Path, config: Config):
    rig = Rig(home, config)
    done: list[tuple[str, dict[str, Any]]] = []
    rig.bridge.act = lambda a, args: done.append((a, args)) or {"ok": True, "text": "Gaming mode."}
    rig.bridge.extra = lambda: {"mode": "gaming", "volume": 30}
    rig.api.send("to_pc", {"kind": "do", "action": "set_mode", "args": {"mode": "gaming"}})
    rig.api.send("to_pc", {"kind": "do", "action": "delete_path", "args": {"path": "C:/"}})
    rig.bridge.tick()
    assert done == [("set_mode", {"mode": "gaming"})]
    r = rig.replies()
    assert r[0]["control"] == "set_mode" and r[0]["ok"]
    assert r[1]["ok"] is False and r[1]["text"] == "Not something the app can do."
    assert rig.api.get()["status"][0]["volume"] == 30


def test_the_app_sends_reminder_times_the_tool_reads(home: Path, config: Config):
    from personal_os.actions import reminders

    env = remote_env(home, config)
    assert tap(env, "set_reminder", text="stand up", at="17:30")["ok"]
    due = reminders.pending(env.conn)[0].due.astimezone()
    assert (due.hour, due.minute) == (17, 30)
    assert tap(env, "todo_add", text="ship the app", project="", at="18:05")["ok"]
