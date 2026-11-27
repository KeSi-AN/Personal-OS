"""Donna on Telegram (ADR-097): your phone, wherever you are.

    PC on      chat with her from your phone: anything you'd type on the dashboard ("activate
               work mode, I'll be at the desk in 5", "what's next on shop-app", "pause music").
    PC off     nothing on this PC can answer, so what you'd want to read is pushed to you before:
               the digest (briefing, the last 24 hours, where your projects stand) at
               telegram.push_at, kept in your Telegram chat to read anywhere.

Opt-in, and set up by you: you make a bot with @BotFather, `personal-os telegram setup` keeps its
token in Windows Credential Manager (never in config.toml or the logs), and you pair your chat
with a one-time code. Only that chat is answered; anyone else who finds the bot gets nothing.

What goes out: your messages and her replies, and the digest, through Telegram's servers (bot
chats aren't end-to-end encrypted). Nothing goes unless this is on. From the phone she can do
what needs no yes (tiers 0 and 1: open apps, music, modes, reminders); anything that would ask
for your yes is refused there, as nobody is at the PC to see the question. A message that waited
while the PC was off or asleep isn't acted on late: she says when it came and asks again.

Long polling (getUpdates): no webhook, no open port, nothing reachable from outside.
"""

from __future__ import annotations

import contextlib
import re
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from personal_os.core.clock import Clock
from personal_os.core.logging import get_logger
from personal_os.storage import repo

_log = get_logger(__name__)

KEYRING_SERVICE = "personal-os"
TOKEN_KEY = "telegram-bot-token"
API = "https://api.telegram.org"
CHAT_KEY = "telegram.chat_id"
PAIR_KEY = "telegram.pair_code"  # "code|expires (iso)"
OFFSET_KEY = "telegram.offset"
PUSHED_KEY = "telegram.pushed"  # the last push slot sent: "YYYY-MM-DD HH:MM"
PAIR_TTL = timedelta(minutes=10)
STALE = timedelta(minutes=10)  # asked longer ago than this (the PC was off): not done late
PUSH_GRACE = timedelta(hours=3)  # a push slot missed by more than this is skipped
MAX_TEXT = 4000  # Telegram's limit is 4096 characters a message


class TelegramError(Exception):
    """Telegram refused or couldn't be reached. Never carries the token (it's in the URL)."""


# --- the token, in Windows Credential Manager ---------------------------------------------------


def token() -> str | None:
    import keyring

    try:
        value: str | None = keyring.get_password(KEYRING_SERVICE, TOKEN_KEY)
    except Exception:
        return None
    return value or None


def store_token(value: str) -> None:
    import keyring

    keyring.set_password(KEYRING_SERVICE, TOKEN_KEY, value.strip())


def forget_token() -> None:
    import keyring

    with contextlib.suppress(Exception):
        keyring.delete_password(KEYRING_SERVICE, TOKEN_KEY)


_TOKEN_SHAPE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,50}$")


def looks_like_token(value: str) -> bool:
    return bool(_TOKEN_SHAPE.match(value.strip()))


# --- the Bot API --------------------------------------------------------------------------------


class Api(Protocol):
    def me(self) -> dict[str, Any]: ...
    def updates(self, offset: int, timeout: int) -> list[dict[str, Any]]: ...
    def send(self, chat_id: int, text: str) -> None: ...


class HttpApi:
    def __init__(self, bot_token: str) -> None:
        import httpx

        self._base = f"{API}/bot{bot_token}"
        self._client = httpx.Client(timeout=httpx.Timeout(40.0, connect=10.0))

    def _call(self, method: str, **params: Any) -> Any:
        import httpx

        try:
            r = self._client.post(f"{self._base}/{method}", json=params)
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramError(type(exc).__name__) from None  # its text has the URL: no token
        if not isinstance(data, dict) or not data.get("ok"):
            why = data.get("description", "refused") if isinstance(data, dict) else "refused"
            raise TelegramError(str(why))
        return data["result"]

    def me(self) -> dict[str, Any]:
        result: dict[str, Any] = self._call("getMe")
        return result

    def updates(self, offset: int, timeout: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._call(
            "getUpdates", offset=offset, timeout=timeout, allowed_updates=["message"]
        )
        return result

    def send(self, chat_id: int, text: str) -> None:
        for part in chunks(text):
            self._call("sendMessage", chat_id=chat_id, text=part, disable_web_page_preview=True)


def chunks(text: str, size: int = MAX_TEXT) -> list[str]:
    """Split a long message at line breaks, so each part is under Telegram's limit."""
    out: list[str] = []
    rest = text.strip() or "…"
    while len(rest) > size:
        cut = rest.rfind("\n", 0, size)
        cut = cut if cut > size // 2 else size
        out.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    out.append(rest)
    return out


# --- pairing: only your chat is answered -------------------------------------------------------


def paired_chat(conn: sqlite3.Connection) -> int | None:
    value = repo.get_setting(conn, CHAT_KEY)
    try:
        return int(str(value)) if value not in (None, "") else None
    except ValueError:
        return None


def new_pair_code(conn: sqlite3.Connection, clock: Clock) -> str:
    code = f"{secrets.randbelow(10**6):06d}"
    expires = (clock.now() + PAIR_TTL).isoformat()
    repo.set_setting(conn, PAIR_KEY, f"{code}|{expires}", clock)
    return code


_PAIR = re.compile(r"^/?(?:start|pair)\s+(\d{6})\s*$", re.I)


def try_pair(conn: sqlite3.Connection, clock: Clock, chat_id: int, text: str) -> bool:
    """`/start 123456` (what the setup link sends) or `/pair 123456` with a live code: this chat
    becomes the one Donna answers, and the code is used up."""
    m = _PAIR.match(text.strip())
    stored = str(repo.get_setting(conn, PAIR_KEY) or "")
    if not m or "|" not in stored:
        return False
    code, expires = stored.split("|", 1)
    try:
        live = clock.now() < datetime.fromisoformat(expires)
    except ValueError:
        live = False
    if not (live and secrets.compare_digest(code, m[1])):
        return False
    repo.set_setting(conn, CHAT_KEY, str(chat_id), clock)
    repo.set_setting(conn, PAIR_KEY, "", clock)
    return True


def unpair(conn: sqlite3.Connection, clock: Clock) -> None:
    repo.set_setting(conn, CHAT_KEY, "", clock)


# --- what's pushed: the digest -----------------------------------------------------------------


def digest(conn: sqlite3.Connection, cfg: Any, clock: Clock) -> str:
    """The briefing, the last 24 hours, and where the projects you touched stand: what you'd
    want to read on your phone with the PC off. Names and summaries only, never page titles."""
    from personal_os.context import activity, briefing
    from personal_os.projects import brief
    from personal_os.projects.registry import load_projects
    from personal_os.web.brief import narrative

    now = clock.now()
    kind: Literal["morning", "evening"] = "morning" if now.astimezone().hour < 15 else "evening"
    out: list[str] = []
    try:
        b = briefing.build(conn, clock, kind)
        out.append(f"{b.title}.\n" + "\n".join(b.lines))
    except Exception as exc:
        _log.warning("digest: no briefing", extra={"fields": {"exc_type": type(exc).__name__}})
    projects = {p.id: p for p in load_projects(conn)}
    names = {pid: p.name for pid, p in projects.items()}
    bd = activity.breakdown(conn, now - timedelta(hours=24), now, activity.load_cache(cfg.data_dir))
    out.append("Last 24 hours: " + narrative(bd, names))
    worked = sorted(((ms, pid) for pid, ms in bd.by_project.items() if pid in projects),
                    reverse=True)[:4]  # fmt: skip
    for _ms, pid in worked:
        out.append(brief.build(conn, projects[pid]).said("status", now))
    return "\n\n".join(x for x in out if x.strip())


def push_due(conn: sqlite3.Connection, cfg: Any, now: datetime) -> str | None:
    """The push slot ("YYYY-MM-DD HH:MM") to send now, if any: the latest one passed today,
    not sent yet, and missed by under PUSH_GRACE (the PC was off at 08:30, on at 10: still sent;
    on at 20:00: the morning one is skipped)."""
    tg = cfg.telegram
    if not (tg.enabled and tg.push):
        return None
    local = now.astimezone()
    passed = []
    for t in tg.push_at:
        h, m = (int(x) for x in t.split(":"))
        at = local.replace(hour=h, minute=m, second=0, microsecond=0)
        if at <= local < at + PUSH_GRACE:
            passed.append(at)
    if not passed:
        return None
    slot = f"{max(passed):%Y-%m-%d %H:%M}"
    return None if repo.get_setting(conn, PUSHED_KEY) == slot else slot


# --- the bridge ----------------------------------------------------------------------------------

HELP = (
    "I'm Donna, on your PC. Ask me anything you'd ask at the desk, for example:\n"
    "• activate work mode, I'll be at the desk in 5\n"
    "• what's next on shop-app / catch me up on chordus\n"
    "• what did I do today / pause music / remind me at 6 to call mum\n\n"
    "/brief  the digest: briefing, last 24 hours, your projects\n"
    "/ready  work mode, your work apps, the model loaded\n"
    "/unpair  stop answering this chat\n\n"
    "Anything that needs your yes waits for you at the PC."
)


@dataclass
class Message:
    chat_id: int
    text: str
    at: datetime


class Bridge:
    """Reads your messages, answers them, and sends the digest when it's due. `turn` answers
    free text (a dashboard-style chat turn: (reply, details)); `ready` gets work ready."""

    def __init__(
        self,
        cfg: Any,
        clock: Clock,
        api: Api,
        conn: Callable[[], sqlite3.Connection],
        turn: Callable[[str], tuple[str, str]],
        ready: Callable[[], str],
    ) -> None:
        self.cfg, self.clock, self.api, self.conn = cfg, clock, api, conn
        self.turn, self.ready = turn, ready

    def poll(self, timeout: int = 25) -> int:
        """One long poll: handle what came; returns how many messages."""
        with contextlib.closing(self.conn()) as conn:
            offset = int(str(repo.get_setting(conn, OFFSET_KEY) or 0))
        updates = self.api.updates(offset, timeout)
        n = 0
        for u in updates:
            with contextlib.closing(self.conn()) as conn:
                repo.set_setting(conn, OFFSET_KEY, str(int(u["update_id"]) + 1), self.clock)
            msg = _message(u)
            if msg is None:
                continue
            n += 1
            reply = self.handle(msg)
            if reply:
                self.api.send(msg.chat_id, reply)
        return n

    def handle(self, msg: Message) -> str | None:
        with contextlib.closing(self.conn()) as conn:
            paired = paired_chat(conn)
            if paired != msg.chat_id:
                if try_pair(conn, self.clock, msg.chat_id, msg.text):
                    _log.info("telegram paired")
                    return "Paired: I'll answer you here, and only here.\n\n" + HELP
                return None  # not your chat: nothing, not even "who are you"
        text = msg.text.strip()
        command = text.split()[0].lower().split("@")[0] if text.startswith("/") else ""
        if command in ("/start", "/help"):
            return HELP
        if command == "/unpair":
            with contextlib.closing(self.conn()) as conn:
                unpair(conn, self.clock)
            return "Unpaired. Pair again with `personal-os telegram pair` on the PC."
        if command == "/brief":
            with contextlib.closing(self.conn()) as conn:
                return digest(conn, self.cfg, self.clock)
        late = self.clock.now() - msg.at
        if late > STALE:  # it waited while the PC was off or asleep
            return (f"This came at {msg.at.astimezone():%H:%M} while your PC was off or asleep, "
                    "so I didn't act on it late. Send it again if you still want it.")  # fmt: skip
        if command == "/ready":
            return self.ready()
        if command:
            return "I don't know that command.\n\n" + HELP
        reply, details = self.turn(text)
        return reply + (f"\n\n{details}" if details and details not in reply else "")

    def push(self) -> bool:
        """Send the digest if a push slot is due; True if sent."""
        with contextlib.closing(self.conn()) as conn:
            slot = push_due(conn, self.cfg, self.clock.now())
            chat = paired_chat(conn)
            if slot is None or chat is None:
                return False
            text = digest(conn, self.cfg, self.clock)
            self.api.send(chat, text)
            repo.set_setting(conn, PUSHED_KEY, slot, self.clock)
        _log.info("telegram digest pushed")
        return True


def _message(update: dict[str, Any]) -> Message | None:
    from datetime import UTC

    m = update.get("message") or {}
    text = m.get("text")
    chat = (m.get("chat") or {}).get("id")
    if not isinstance(text, str) or not isinstance(chat, int):
        return None  # photos, stickers, joins: nothing to answer
    return Message(chat, text[:1000], datetime.fromtimestamp(int(m.get("date", 0)), UTC))


def run(bridge_for: Callable[[], Bridge | None], stop: Callable[[], bool]) -> None:
    """The daemon's loop: poll while on, idle while off (checked every 30 s, so turning it on
    or off on Settings takes effect without a restart), back off when Telegram is unreachable."""
    wait = 5.0
    while not stop():
        bridge = bridge_for()
        if bridge is None:
            time.sleep(30)
            continue
        try:
            bridge.push()
            bridge.poll()
            wait = 5.0
        except TelegramError as exc:
            _log.warning("telegram unreachable", extra={"fields": {"why": str(exc)[:80]}})
            time.sleep(wait)
            wait = min(wait * 2, 300.0)
        except Exception as exc:
            _log.warning("telegram turn failed", extra={"fields": {"exc_type": type(exc).__name__}})
            time.sleep(wait)
