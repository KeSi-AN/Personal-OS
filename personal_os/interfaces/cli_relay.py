"""`personal-os relay`: the Donna app on your phone (integrations/relay.py, ADR-098)."""

from __future__ import annotations

import typer

from personal_os.config.loader import set_value
from personal_os.core.clock import SystemClock
from personal_os.integrations import relay
from personal_os.interfaces.cli import _config, _open, _state, app

relay_app = typer.Typer(help="The Donna phone app, through your own Supabase project (opt-in).")
app.add_typer(relay_app, name="relay")

STEPS = """Setting up the Donna app's relay (5 minutes):
  1. At supabase.com, make a new project (free tier is fine; not shop_app's).
  2. In it: SQL Editor -> New query -> paste what `personal-os relay sql` prints -> Run.
  3. Project Settings -> API: copy the Project URL and the publishable (anon) key.
Everything the PC puts there is encrypted with a key only your PC and phone have."""


def _show_pairing(link: relay.Link) -> None:
    import segno

    typer.echo("Scan this with the Donna app (Pair -> Scan). It holds your key: don't share it.")
    segno.make(link.pairing(), error="m").terminal(compact=True)
    typer.echo("Or open Settings -> Phone -> Pair the Donna app on the dashboard.")


@relay_app.command("sql")
def sql() -> None:
    """Print the SQL to run once in your Supabase project's SQL editor."""
    typer.echo(relay.SQL.read_text("utf-8"))


@relay_app.command("setup")
def setup() -> None:
    """Connect your Supabase project, check it, and pair the app."""
    typer.echo(STEPS)
    try:
        url = relay.normal_url(typer.prompt("Project URL"))
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(1) from None
    key = typer.prompt("Publishable (anon) key").strip()
    link = relay.Link(url, key, relay.new_secret())
    try:
        relay.Api(link).get()  # the functions exist and the key works
    except relay.RelayError as exc:
        typer.echo(f"Supabase said: {exc}")
        raise typer.Exit(1) from None
    relay.save_link(link)
    set_value("relay.enabled", True, _state.home)
    typer.echo("Connected. Personal OS sends the first copies within a minute of running.")
    _show_pairing(link)


@relay_app.command("pair")
def pair(
    new: bool = typer.Option(False, "--new", help="A new key: the paired phone stops working."),
) -> None:
    """Show the pairing QR code again (with --new, make a new key first)."""
    link = relay.load_link()
    if link is None:
        typer.echo("Not set up yet: personal-os relay setup")
        raise typer.Exit(1)
    if new:
        try:
            relay.Api(link).forget()
        except relay.RelayError as exc:
            typer.echo(f"The old copies couldn't be deleted ({exc}); they stay unreadable.")
        link = relay.Link(link.url, link.key, relay.new_secret())
        relay.save_link(link)
    _show_pairing(link)


@relay_app.command("status")
def status() -> None:
    """Is it on, and what's in Supabase now?"""
    cfg = _config()
    link = relay.load_link()
    typer.echo(f"Relay: {'on' if cfg.relay.enabled else 'off'}; "
               f"{'set up with ' + link.url if link else 'not set up'}.")  # fmt: skip
    if link:
        try:
            for kind, (_obj, at) in sorted(relay.Api(link).get().items()):
                typer.echo(f"  {kind:<10} updated {at}")
        except relay.RelayError as exc:
            typer.echo(f"  Supabase: {exc}")


@relay_app.command("push")
def push() -> None:
    """Send fresh copies now (the daemon does it every 10 minutes)."""
    cfg = _config()
    link = relay.load_link()
    if link is None:
        typer.echo("Not set up yet: personal-os relay setup")
        raise typer.Exit(1)
    conn, _ = _open(cfg, None)
    api = relay.Api(link)
    clock = SystemClock()
    for kind, obj in relay.snapshots(conn, cfg, clock).items():
        api.put(kind, obj)
    api.put("status", relay.status(cfg, clock))
    typer.echo("Sent.")


@relay_app.command("off")
def off(
    forget: bool = typer.Option(False, "--forget", help="Also delete it all from Supabase."),
) -> None:
    """Stop the relay (with --forget, delete the copies in Supabase and the key here)."""
    set_value("relay.enabled", False, _state.home)
    if forget:
        link = relay.load_link()
        if link is not None:
            try:
                relay.Api(link).forget()
            except relay.RelayError as exc:
                typer.echo(f"Supabase: {exc}")
        relay.forget_link()
    typer.echo("Relay off." + (" Its data and key are deleted." if forget else ""))
