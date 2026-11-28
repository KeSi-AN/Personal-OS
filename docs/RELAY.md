# The Donna app's relay

How the phone app (`mobile/`) and Personal OS talk through your own Supabase project without
Supabase being able to read anything (ADR-098). The PC side is
`personal_os/integrations/relay.py`, the app side `mobile/lib/relay/`, the database side
`personal_os/integrations/relay.sql`.

```
 PC (Personal OS)                 Supabase (yours)                    Phone (Donna app)
 ─────────────────                ────────────────                    ─────────────────
 every minute: status   ──put──▶  relay_snapshots     ◀──get──   Today, Projects (cached
 every 10 min: digest,            (one sealed copy                 on the phone: readable
   projects, plans                 per kind)                        with no internet)
 every 3 s: read        ◀─read──  relay_messages      ◀──send──  chat, "get ready", refresh
 reply                  ──send──▶  (3 days, 500 max)  ──read──▶  Donna's replies
```

## Keys

Pairing makes a 32-byte random **secret** on the PC, shown once as a QR code (dashboard →
Settings → Phone → Pair the Donna app, or `personal-os relay pair`). From it:

| | How | Who has it |
|---|---|---|
| token | `sha256("donna-relay-token:" + secret)`, hex | PC, phone; Supabase gets it with each call and stores only `sha256(token)` as the channel |
| key | `sha256("donna-relay-key:" + secret)`, 32 bytes | PC and phone only |

The secret lives in Windows Credential Manager on the PC and in Android's Keystore-backed
secure storage on the phone (app backups are off). `personal-os relay pair --new` makes a new
secret: the old phone stops working and the old copies are deleted.

## Sealing

`base64( nonce[12] || AES-256-GCM(key, nonce, utf8(json), aad = kind) || tag[16] )`

The kind (`status`, `digest`, `projects`, `plans`, `to_pc`, `to_phone`) is the associated
data, so a copy can't be moved to another slot unnoticed. `tests/test_relay.py` writes
`mobile/test/fixtures/relay_vector.json`, which the app's tests open: both sides agree.

## What's in it

| kind | what | sent |
|---|---|---|
| `status` | `{at, pc, mode, v}` | every minute while Personal OS runs: the app shows the PC as on if it's under 3 minutes old |
| `digest` | the briefing (title, lines), the last 24 hours (narrative, minutes by category and project) | when it changes, checked every 10 minutes |
| `projects` | each project's brief: about, GitHub, last worked, in progress, blockers, next, to-dos, time this week | same |
| `plans` | pending reminders, open to-dos | same |

Messages to the PC: `{kind: "chat", text, at}`, `{kind: "ready", at}`, `{kind: "refresh", at}`,
and taps: `{kind: "do", action, args, at}`. Replies: `{re: <message id>, text, details?, late?,
silent?, ok?, control?, at}`; a tap's reply carries `control` (the action) and the PC puts a
fresh `status` before answering, so the app shows the change at once.

The taps (`personal_os/integrations/remote.py`) are an allowlist: `set_mode`, `music`, `media`,
`set_volume`, `set_brightness`, `lock_screen`, `set_reminder`, `cancel_reminder`, `todo_add`,
`todo_done`, `project_note`, `open_app`, `close_app`, `project_resume`, `end_rest` (each through
the executor, with only its listed arguments), and `break` (Donna quiet and no nudges),
`snooze_nudges`, `pause_capture`, `resume_capture`, `keep_on_gpu`, `sync_projects`, `ready`.
The `status` also says what the controls show: break and nudge snooze ends, capture paused,
keep on GPU, now playing, volume, battery, how many reminders. A request more than 10
minutes old when the PC reads it (it was off or asleep) is answered with `late: true` and not
acted on. From the phone Donna does only what needs no yes.

## Supabase

`relay.sql` makes two tables with row level security on and no policies (the API can't touch
them directly) and five `security definer` functions the publishable key may call:
`relay_put`, `relay_get`, `relay_send`, `relay_read`, `relay_forget`. Each takes the token. What
someone with your publishable key alone can do: write junk into a channel they make up (it's
capped and expires); they can't find or read yours without its token, and can't open anything
without the key.
