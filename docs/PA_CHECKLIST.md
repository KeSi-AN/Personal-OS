# What a personal assistant usually does, and where Donna is

Written 27 Nov from her tools (64), her rules, and what you actually asked her in the voice log.
The point is to find what's missing without you running into each gap, and to add the missing
pieces as **rules** where possible: rules are instant, the same every time, and don't make the
model's prompt longer (each tool added costs about 60 tokens on every cold start, and a 4B model
chooses worse from a longer menu).

✅ has it · ◐ partly · ❌ missing. Priority: **1** build next, **2** soon, **3** later or not at all.

## Time and reminders

| Capability | Donna | How it would work | Priority |
|---|---|---|---|
| Reminders at a time or in N minutes; change, cancel, snooze | ✅ | rules (`reminder_parse`) | |
| Repeating reminders ("every day at 9", "every Monday", "weekdays at 6") | ❌ | a `repeat` on reminders; the daemon sets the next one when one goes off | **1** |
| Timers and countdowns ("set a timer for 10 minutes", "how long's left?", "cancel the timer") | ❌ | a timer is a reminder with no message and a "time's up" alert; "how long's left" by rules | **1** |
| What time / day / date is it | ◐ | time by rules; date and "what's the date on Friday" missing | 2 |
| Time zones ("what time is it in London") | ❌ | rules over `zoneinfo`, no network | 3 |
| Get my desk ready ("activate work mode, I'll be there in 5") | ✅ | rules: work mode, work apps, model loaded (ADR-097) | |
| Focus sessions ("focus for 50 minutes", pomodoro) | ◐ | work mode plus a timer, nudges held off till it ends, a break offered after | 2 |
| A plan for the day ("what's on today") | ◐ | the briefing; add the day's reminders, overdue to-dos and calendar in one spoken answer | 2 |

## Your computer

| Capability | Donna | How it would work | Priority |
|---|---|---|---|
| Open, close, switch apps and windows; volume, brightness, lock, screenshot | ✅ | rules and tools | |
| Music: play, pause, next, what's playing, a song by name | ✅ | rules (ADR-084, 089) | |
| Find a file by name ("where's my resume", "open the latest invoice") | ❌ | a name index of your watched folders (the fs observer already sees them) | **1** |
| Type what I say into the app in front ("type: see you at 5") | ❌ | dictation into the focused window (`SendInput`), tier 1, never into password fields | 2 |
| Read out or summarise what's selected | ❌ | copy the selection, read or summarise it (captured content: taints what follows) | 2 |
| Undo that, by voice | ◐ | the action log has undo (dashboard); add "undo that" as a rule for the last action | **1** |
| Clipboard: what's on it, earlier items | ◐ | copy to it exists; history would be new capture (privacy decision) | 3 |
| Remind me when I open X / get to work | ❌ | context triggers on the window observer | 3 |

## Knowledge and answers

| Capability | Donna | How it would work | Priority |
|---|---|---|---|
| What did I do, where did I leave off, how long on X | ✅ | recall with evidence; project questions (ADR-089, 092) | |
| What is project X, its GitHub link, what's next on it | ✅ | rules over its README, plans and backlogs, synced when you choose (ADR-097) | |
| General questions, writing help | ✅ | the model | |
| Quick sums and conversions ("15% of 2,400", "5 miles in km") | ◐ | the model can, slowly and sometimes wrong; a small safe calculator rule is instant | **1** |
| Search the web, read the page in front | ✅ | browser tools | |
| Weather, news, live facts | ❌ | needs the internet: opt-in only, like Google, if at all | 3 |
| Translate a phrase | ◐ | the model; fine for short phrases | 3 |

## People and messages

| Capability | Donna | How it would work | Priority |
|---|---|---|---|
| Calendar today, unread mail | ◐ | Google, read-only and opt-in (not connected yet) | 2 |
| Reach me on my phone: chat while the PC is on, read summaries when it's off | ✅ | your own Telegram bot, opt-in (ADR-097, docs/PHONE.md) | |
| Send a message ("tell Mum I'm late") | ❌ | WhatsApp Web through the browser, always confirmed | 3 |
| Add a calendar event | ❌ | needs Google write access: a decision of its own | 3 |

## Talking with her

| Capability | Donna | How it would work | Priority |
|---|---|---|---|
| Replies to what she just said ("snooze", "done", "later", "tell me more") | ◐ | built one at a time so far (the nudge's snooze); one layer for every announcement: a reminder going off, a nudge, a question | **1** |
| Notice her own misses | ✅ | `voice misses` (27 Nov) | |
| Several requests at once | ✅ | rules split and run them (ADR-086) | |
| Things to do later ("when you're back, pause music") | ❌ | she says she can't; a "later" queue run when a rest ends or at a time | 2 |
| Rest, quiet, take 5 | ✅ | ADR-085 | |

## Suggested order

1. **Replies to what she just said**, for every announcement at once (reminder → "snooze", "done", "in 10"; nudge → as now; question → yes/no/later).
2. **Repeating reminders and timers**: the most common PA requests she can't do.
3. **"Undo that"** and **quick sums**, both small rules.
4. **Find a file by name.**
5. Then focus sessions, a spoken day plan, dictation, reading the selection, and the "later" queue.

Each one gets bench cases first (docs/BENCH.md), so it's measured on what you'd actually say.

## Also found on 27 Nov

- **Personal OS was off from 24 to 27 Nov** (nothing captured): autostart is off, so it didn't
  start again after the PC restarted. On catching up, the bus filled and 1,547 browser events
  were dropped. Turning autostart on (`personal-os autostart`) is your call.
- **A history answer on a busy day is slow**: "summarise today" took 33-36 s with 12 commits
  in the day, because recall reads its whole evidence pack afresh. Smaller packs, or a shared
  prompt start with the agent, would bring it down (the bench allows it 45 s for now).

