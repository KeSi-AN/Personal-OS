"""Donna's phone relay (ADR-098): the Donna app on your phone, anywhere, PC on or off.

    PC  -> Supabase   copies of what you'd look at (status, digest, projects, reminders),
                      replaced as they change, so the app shows them with the PC off
    app -> PC         chat, "get ready for work", "refresh", picked up every few seconds
    PC  -> app        Donna's replies

Your own Supabase project holds it (`personal-os relay setup`, then run relay.sql once). It's
end-to-end encrypted: pairing makes a 32-byte secret, shown once as a QR code for the app; from
it come a token (which Supabase sees only hashed, to find your channel) and an AES-256-GCM key
(which never leaves the PC and the phone). Every copy and message is sealed with that key, its
kind bound in as associated data, so Supabase stores ciphertext only.

From the phone Donna does what needs no yes (the same as Telegram, integrations/telegram.py);
a request that waited while the PC was off isn't acted on late.

The protocol the app follows (mobile/lib/relay/): docs/RELAY.md.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from personal_os.core.clock import Clock
from personal_os.core.logging import get_logger
from personal_os.storage import repo

_log = get_logger(__name__)

KEYRING_SERVICE = "personal-os"
KEYRING_KEY = "relay"  # {"url", "key", "secret"} as JSON
AFTER_KEY = "relay.after"  # the last phone message read
VERSION = 1
STALE = timedelta(minutes=10)
POLL_S = 3.0  # how soon a tap in the app is seen
STATUS_EVERY_S = 60.0
SNAPSHOT_EVERY_S = 600.0
SQL = Path(__file__).with_name("relay.sql")


class RelayError(Exception):
    """Supabase refused or couldn't be reached. Never carries the secret or the token."""


# --- keys -----------------------------------------------------------------------------------------


def token_of(secret: bytes) -> str:
    return hashlib.sha256(b"donna-relay-token:" + secret).hexdigest()


def key_of(secret: bytes) -> bytes:
    return hashlib.sha256(b"donna-relay-key:" + secret).digest()


def seal(key: bytes, aad: str, obj: Any) -> str:
    """JSON, encrypted: base64(nonce 12 bytes + ciphertext + tag 16 bytes)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, data, aad.encode())).decode()


def unseal(key: bytes, aad: str, body: str) -> Any:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        raw = base64.b64decode(body)
        return json.loads(AESGCM(key).decrypt(raw[:12], raw[12:], aad.encode()))
    except (InvalidTag, ValueError) as exc:
        raise RelayError("a message that isn't ours (or was changed)") from exc


# --- where it's kept: Windows Credential Manager ----------------------------------------------


@dataclass(frozen=True)
class Link:
    url: str  # https://<project>.supabase.co
    key: str  # the project's publishable (anon) key: public by design
    secret: bytes  # the pairing secret: never leaves the PC and the phone

    @property
    def token(self) -> str:
        return token_of(self.secret)

    @property
    def aes(self) -> bytes:
        return key_of(self.secret)

    def pairing(self) -> str:
        """What the QR code holds for the app."""
        return json.dumps({"v": VERSION, "url": self.url, "key": self.key,
                           "secret": base64.b64encode(self.secret).decode(),
                           "name": socket.gethostname()}, separators=(",", ":"))  # fmt: skip


def load_link() -> Link | None:
    import keyring

    try:
        raw = keyring.get_password(KEYRING_SERVICE, KEYRING_KEY)
        d = json.loads(raw) if raw else None
        return Link(d["url"], d["key"], base64.b64decode(d["secret"])) if d else None
    except Exception:
        return None


def save_link(link: Link) -> None:
    import keyring

    secret = base64.b64encode(link.secret).decode()
    value = json.dumps({"url": link.url, "key": link.key, "secret": secret})
    keyring.set_password(KEYRING_SERVICE, KEYRING_KEY, value)


def forget_link() -> None:
    import keyring

    with contextlib.suppress(Exception):
        keyring.delete_password(KEYRING_SERVICE, KEYRING_KEY)


def new_secret() -> bytes:
    return secrets.token_bytes(32)


def normal_url(url: str) -> str:
    """The project's address alone: Supabase's API page shows it with /rest/v1/ after it,
    which the relay adds itself."""
    from urllib.parse import urlsplit

    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError("the project URL starts with https://")
    return f"https://{parts.netloc}"


# --- Supabase (PostgREST functions) -----------------------------------------------------------


class Api:
    def __init__(self, link: Link, client: Any = None) -> None:
        import httpx

        self.link = link
        self._client = client or httpx.Client(timeout=httpx.Timeout(20.0, connect=10.0))

    def _rpc(self, fn: str, **args: Any) -> Any:
        import httpx

        headers = {"apikey": self.link.key, "Content-Type": "application/json"}
        if not self.link.key.startswith("sb_"):  # an older anon key (a JWT) goes here too
            headers["Authorization"] = f"Bearer {self.link.key}"
        try:
            r = self._client.post(f"{self.link.url}/rest/v1/rpc/{fn}", json=args, headers=headers)
        except httpx.HTTPError as exc:
            raise RelayError(type(exc).__name__) from None
        if r.status_code >= 400:
            try:
                why = str(r.json().get("message", ""))[:120]
            except ValueError:
                why = ""
            if "function" in why.lower():  # PostgREST: "Could not find the function ..."
                why = "the relay isn't set up in Supabase yet: run relay.sql in its SQL editor"
            elif r.status_code == 404:
                why = "nothing at that address: check the Project URL"
            raise RelayError(f"{r.status_code} {why}".strip())
        return r.json() if r.content else None

    def put(self, kind: str, obj: Any) -> None:
        self._rpc("relay_put", p_token=self.link.token, p_kind=kind,
                  p_body=seal(self.link.aes, kind, obj))  # fmt: skip

    def get(self) -> dict[str, tuple[Any, str]]:
        rows = self._rpc("relay_get", p_token=self.link.token) or []
        return {r["kind"]: (unseal(self.link.aes, r["kind"], r["body"]), r["updated_at"])
                for r in rows}  # fmt: skip

    def send(self, direction: str, obj: Any) -> int:
        return int(self._rpc("relay_send", p_token=self.link.token, p_direction=direction,
                             p_body=seal(self.link.aes, direction, obj)))  # fmt: skip

    def read(self, direction: str, after: int) -> list[tuple[int, Any, str]]:
        """(id, message, created_at) after `after`; one that won't open is skipped."""
        out = []
        for r in self._rpc("relay_read", p_token=self.link.token, p_direction=direction,
                           p_after=after) or []:  # fmt: skip
            try:
                out.append((int(r["id"]), unseal(self.link.aes, direction, r["body"]),
                            r["created_at"]))  # fmt: skip
            except RelayError:
                _log.warning("relay: a message didn't open")
                out.append((int(r["id"]), None, r["created_at"]))
        return out

    def forget(self) -> None:
        self._rpc("relay_forget", p_token=self.link.token)


# --- what the app shows -------------------------------------------------------------------------


def _minutes(ms: int) -> int:
    return round(ms / 60_000)


def snapshots(conn: sqlite3.Connection, cfg: Any, clock: Clock) -> dict[str, Any]:
    """Everything but the status: the digest, your projects, reminders and to-dos."""
    from personal_os.actions import reminders
    from personal_os.context import activity, briefing
    from personal_os.projects import brief, items
    from personal_os.projects.registry import NONE_PROJECT, load_projects
    from personal_os.web.brief import narrative

    now = clock.now()
    projects = [p for p in load_projects(conn) if p.id != NONE_PROJECT]
    names = {p.id: p.name for p in projects}
    bd = activity.breakdown(conn, now - timedelta(hours=24), now, activity.load_cache(cfg.data_dir))
    kind = "morning" if now.astimezone().hour < 15 else "evening"
    b = briefing.build(conn, clock, kind)  # type: ignore[arg-type]
    digest = {
        "at": now.isoformat(),
        "title": b.title,
        "lines": b.lines,
        "last24": narrative(bd, names),
        "active_min": _minutes(bd.active_ms),
        "by_category": {c: _minutes(ms) for c, ms in bd.by_category.items() if ms >= 60_000},
        "by_project": [{"id": pid, "name": names.get(pid, pid), "min": _minutes(ms)}
                       for pid, ms in sorted(bd.by_project.items(), key=lambda kv: -kv[1])
                       if pid in names and ms >= 60_000],
    }  # fmt: skip
    week = activity.breakdown(conn, now - timedelta(days=7), now, activity.load_cache(cfg.data_dir))
    cards = []
    for p in projects:
        x = brief.build(conn, p)
        cards.append({
            "id": p.id, "name": x.name, "about": x.about, "github": x.github,
            "last_at": x.last_at.isoformat() if x.last_at else None, "last_what": x.last_what,
            "in_progress": x.in_progress, "blockers": x.blockers, "next": x.next_steps,
            "todos": x.todos, "week_min": _minutes(week.by_project.get(p.id, 0)),
            "status": x.said("status", now),
        })  # fmt: skip
    cards.sort(key=lambda c: c["last_at"] or "", reverse=True)
    due = [{"text": r.text, "due": r.due.isoformat()} for r in reminders.pending(conn)[:20]]
    todos = [{"title": t.title, "project": names.get(t.project_id or "", "")}
             for t in items.todos(conn, limit=30)]  # fmt: skip
    return {"digest": digest, "projects": cards[:40],
            "plans": {"reminders": due, "todos": todos}}  # fmt: skip


def status(cfg: Any, clock: Clock) -> dict[str, Any]:
    from personal_os.core import modes

    return {"at": clock.now().isoformat(), "pc": socket.gethostname(), "v": VERSION,
            "mode": modes.current(cfg.runtime_dir)}  # fmt: skip


# --- the loop on the PC -------------------------------------------------------------------------


class Bridge:
    """Pushes the copies and answers the app. `turn(text) -> (reply, details)` and `ready()`
    are the same remote turns Telegram uses (daemon.py)."""

    def __init__(
        self,
        cfg: Any,
        clock: Clock,
        api: Api,
        conn: Callable[[], sqlite3.Connection],
        turn: Callable[[str], tuple[str, str]],
        ready: Callable[[], str],
        act: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        extra: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.cfg, self.clock, self.api, self.conn = cfg, clock, api, conn
        self.turn, self.ready = turn, ready
        self.act = act  # the app's taps (integrations/remote.py)
        self.extra = extra  # what its controls show: break, music, volume... (remote.state)
        self._last_status = 0.0
        self._last_push = 0.0
        self._hashes: dict[str, str] = {}

    def status(self) -> dict[str, Any]:
        out = status(self.cfg, self.clock)
        if self.extra is not None:
            try:
                out |= self.extra()
            except Exception as exc:
                why = {"exc_type": type(exc).__name__}
                _log.warning("relay: no control state", extra={"fields": why})
        return out

    def push(self, *, force: bool = False) -> int:
        """Copies that changed since they were last sent; returns how many were sent."""
        with contextlib.closing(self.conn()) as conn:
            snaps = snapshots(conn, self.cfg, self.clock)
        sent = 0
        for kind, obj in snaps.items():
            stable = {k: v for k, v in obj.items() if k != "at"} if isinstance(obj, dict) else obj
            h = hashlib.sha256(json.dumps(stable, sort_keys=True, default=str).encode()).hexdigest()
            if force or self._hashes.get(kind) != h:
                self.api.put(kind, obj)
                self._hashes[kind] = h
                sent += 1
        self._last_push = time.monotonic()
        return sent

    def tick(self) -> int:
        """One round: the status every minute, copies every 10 minutes, the app's requests.
        Returns how many requests were answered."""
        mono = time.monotonic()
        if mono - self._last_status >= STATUS_EVERY_S:
            self.api.put("status", self.status())
            self._last_status = mono
        if mono - self._last_push >= SNAPSHOT_EVERY_S or not self._last_push:
            self.push()
        with contextlib.closing(self.conn()) as conn:
            after = int(str(repo.get_setting(conn, AFTER_KEY) or 0))
        answered = 0
        for mid, msg, created in self.api.read("to_pc", after):
            with contextlib.closing(self.conn()) as conn:
                repo.set_setting(conn, AFTER_KEY, str(mid), self.clock)
            if not isinstance(msg, dict):
                continue
            reply = self.handle(msg, created)
            if reply is not None:
                self.api.send("to_phone", {"re": mid, "at": self.clock.now().isoformat(), **reply})
                answered += 1
        return answered

    def handle(self, msg: dict[str, Any], created: str) -> dict[str, Any] | None:
        kind = str(msg.get("kind", ""))
        if kind == "refresh":
            self.push(force=True)
            self.api.put("status", self.status())
            return {"text": "Up to date.", "silent": True}
        try:
            at = datetime.fromisoformat(created)
        except ValueError:
            at = self.clock.now()
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if self.clock.now() - at > STALE:  # it waited while the PC was off or asleep
            return {"text": f"This came at {at.astimezone():%H:%M} while your PC was off or "
                            "asleep, so I didn't act on it late. Send it again if you still "
                            "want it.", "late": True}  # fmt: skip
        if kind == "ready":
            return {"text": self.ready()}
        if kind == "do":
            from personal_os.integrations import remote

            action = str(msg.get("action", ""))
            raw = msg.get("args")
            args: dict[str, Any] = raw if isinstance(raw, dict) else {}
            if self.act is None or not remote.allowed(action):
                return {"text": "Not something the app can do.", "ok": False, "control": action}
            result = self.act(action, args)
            self.api.put("status", self.status())  # the app sees the change at once
            self._last_status = time.monotonic()
            self._last_push = 0.0  # reminders, to-dos, projects: sent on the next round
            return {**result, "control": action}
        if kind == "chat":
            text = str(msg.get("text", "")).strip()[:1000]
            if not text:
                return None
            reply, details = self.turn(text)
            self._last_push = 0.0  # what she did may change what the app shows: push soon
            return {"text": reply, "details": details}
        return {"text": "This app is newer than Personal OS on your PC: update it there."}


def run(bridge_for: Callable[[], Bridge | None], stop: Callable[[], bool]) -> None:
    """The daemon's loop: every few seconds while on, idle while off (checked every 30 s, so
    the switch on Settings works without a restart), backing off when Supabase is unreachable."""
    wait = POLL_S
    held: Bridge | None = None
    while not stop():
        bridge = bridge_for()
        if bridge is None:
            held = None
            time.sleep(30)
            continue
        if held is None or held.api.link != bridge.api.link:
            held = bridge  # keep its clocks and hashes between rounds
        held.cfg = bridge.cfg
        try:
            held.tick()
            wait = POLL_S
            time.sleep(POLL_S)
        except RelayError as exc:
            _log.warning("relay unreachable", extra={"fields": {"why": str(exc)[:100]}})
            time.sleep(wait)
            wait = min(wait * 2, 300.0)
        except Exception as exc:
            _log.warning("relay round failed", extra={"fields": {"exc_type": type(exc).__name__}})
            time.sleep(wait)
            wait = min(wait * 2, 300.0)
