# Donna on your phone

Four ways, depending on where you are and whether the PC is on. The **Donna app** (`mobile/`,
set up in [mobile/README.md](../mobile/README.md)) covers all of it; Telegram is the
no-install alternative.

| | PC on, same Wi-Fi | PC on, anywhere | PC off |
|---|---|---|---|
| **Donna app** (your Supabase, end-to-end encrypted, ADR-098) | ✅ chat, work mode, today, projects | ✅ same | ✅ the PC's last copy of today, projects, plans |
| **Dashboard on the phone** (Settings → Phone on the same Wi-Fi) | ✅ today, projects, the brief, ask | ❌ | ❌ |
| **Telegram chat** (your own bot) | ✅ | ✅ ask anything, "activate work mode" | ❌ (answered when it's back, and not acted on late) |
| **Telegram digest** (`telegram.push`) | ✅ | ✅ | ✅ the last ones sent stay in the chat |

Nothing on the PC can answer while it's off or asleep, so what you want to read then has to
have been sent before: that's the digest, at 08:30 and 21:00 by default (`telegram.push_at`).

## Setting up Telegram (5 minutes)

1. In Telegram on your phone, open **@BotFather**, send `/newbot`, give it a name (Donna) and a
   username ending in `bot`. It replies with a token.
2. On the PC: `personal-os telegram setup` and paste the token (it's typed hidden and kept in
   Windows Credential Manager, never in a file).
3. It prints a link: open it on your phone and press **Start**. That pairs your chat; only it is
   answered from then on.
4. To have the digest sent: Settings → Phone → **Send digests to Telegram**.

`personal-os telegram status` says what's on; `personal-os telegram send` sends the digest now;
`personal-os telegram off --forget` turns it off and deletes the token and pairing.

## What you can say

- "activate work mode, I'll be at the desk in 5": work mode, Claude and Brave opened (change the
  list in `[modes] work_apps`), and the model loaded on the GPU with her prompt read.
- "what's next on shop-app", "catch me up on chordus", "github link for roamies"
- "what did I do today", "pause music", "remind me at 6 to call mum"
- `/brief` the digest now, `/ready` the same as "activate work mode", `/unpair`

## What leaves the PC

Your messages, her replies and the digest go through Telegram's servers (bot chats aren't
end-to-end encrypted). The digest has project names, times and summaries, never page titles or
file contents. Nothing is sent unless you set this up. From the phone she won't do anything that
would ask for your yes (closing apps, deleting, running commands): nobody is at the PC to see
the question, so it's declined and she tells you.
