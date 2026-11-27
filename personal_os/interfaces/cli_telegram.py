"""`personal-os telegram`: Donna on your phone (integrations/telegram.py, ADR-097)."""

from __future__ import annotations

import typer

from personal_os.config.loader import set_value
from personal_os.core.clock import SystemClock
from personal_os.integrations import telegram
from personal_os.interfaces.cli import _config, _open, _state, app

telegram_app = typer.Typer(help="Donna on your phone through your own Telegram bot (opt-in).")
app.add_typer(telegram_app, name="telegram")

STEPS = """To make your bot (2 minutes, on your phone):
  1. In Telegram, open @BotFather and send /newbot.
  2. Give it a name (say, Donna) and a username ending in "bot".
  3. BotFather replies with a token like 123456789:AA... Copy it.
Then paste it here. It's kept in Windows Credential Manager, never in a file."""


def _pair_message(username: str, code: str) -> str:
    return (f"Pair your phone in the next 10 minutes: open https://t.me/{username}?start={code}\n"
            f"and press Start, or send the bot: /pair {code}")  # fmt: skip


@telegram_app.command("setup")
def setup() -> None:
    """Connect your own Telegram bot: its token (typed, never echoed), then pair your chat."""
    typer.echo(STEPS)
    tok = typer.prompt("Bot token", hide_input=True).strip()
    if not telegram.looks_like_token(tok):
        typer.echo("That doesn't look like a bot token (digits, a colon, then letters).")
        raise typer.Exit(1)
    try:
        me = telegram.HttpApi(tok).me()
    except telegram.TelegramError as exc:
        typer.echo(f"Telegram didn't accept it: {exc}")
        raise typer.Exit(1) from None
    telegram.store_token(tok)
    set_value("telegram.enabled", True, _state.home)
    cfg = _config()
    conn, _ = _open(cfg, None)
    code = telegram.new_pair_code(conn, SystemClock())
    typer.echo(f"Connected to @{me.get('username')}.")
    typer.echo(_pair_message(str(me.get("username")), code))
    typer.echo("Personal OS must be running to answer. Digests are off until you turn on "
               "`telegram.push` (Settings → Phone).")  # fmt: skip


@telegram_app.command("pair")
def pair() -> None:
    """A new pairing code (the paired chat changes when it's used)."""
    tok = telegram.token()
    if not tok:
        typer.echo("No bot yet: personal-os telegram setup")
        raise typer.Exit(1)
    cfg = _config()
    conn, _ = _open(cfg, None)
    code = telegram.new_pair_code(conn, SystemClock())
    try:
        username = str(telegram.HttpApi(tok).me().get("username"))
    except telegram.TelegramError:
        username = "your_bot"
    typer.echo(_pair_message(username, code))


@telegram_app.command("status")
def status() -> None:
    """Is it on, is a chat paired, are digests pushed?"""
    cfg = _config()
    conn, _ = _open(cfg, None)
    tg = cfg.telegram
    typer.echo(f"Telegram: {'on' if tg.enabled else 'off'}; bot token "
               f"{'stored' if telegram.token() else 'not set'}; chat "
               f"{'paired' if telegram.paired_chat(conn) else 'not paired'}.")  # fmt: skip
    typer.echo(f"Digest: {'pushed at ' + ', '.join(tg.push_at) if tg.push else 'off'}.")


@telegram_app.command("send")
def send() -> None:
    """Send the digest to your paired chat now."""
    cfg = _config()
    conn, _ = _open(cfg, None)
    tok, chat = telegram.token(), telegram.paired_chat(conn)
    if not tok or chat is None:
        typer.echo("Set it up and pair first: personal-os telegram setup")
        raise typer.Exit(1)
    telegram.HttpApi(tok).send(chat, telegram.digest(conn, cfg, SystemClock()))
    typer.echo("Sent.")


@telegram_app.command("off")
def off(
    forget: bool = typer.Option(False, "--forget", help="Also delete the token and pairing."),
) -> None:
    """Stop answering on Telegram (and with --forget, remove the token and pairing)."""
    set_value("telegram.enabled", False, _state.home)
    if forget:
        telegram.forget_token()
        cfg = _config()
        conn, _ = _open(cfg, None)
        telegram.unpair(conn, SystemClock())
    typer.echo("Telegram is off." + (" Token and pairing removed." if forget else ""))
