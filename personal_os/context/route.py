"""What a typed or spoken request is: a briefing, a fact to remember, an action, or a question.

Shared by the overlay and voice so both behave the same way.
"""

from __future__ import annotations

import re
from typing import Literal

from personal_os.context.memory import parse_remember

Route = Literal["stop", "briefing", "remember", "do", "ask", "chat"]

_STOP = re.compile(r"^\s*(stop|cancel|never ?mind|be quiet|shut up|quiet)\W*$", re.I)
# "Brief me", "breif me" (typed in a hurry), "brief me about the last 24 hours" (27 Nov: the
# last two went to recall, which said "I don't have data on that").
_BRIEFING = re.compile(
    r"^\s*(good morning|morning|br(?:ie|ei)f me|br(?:ie|ei)fing|daily br(?:ie|ei)fing|"
    r"morning br(?:ie|ei)fing|end of (the )?day|evening summary|wrap up( the day)?|how was my day)"
    r"(?:\s+(?:about|for|on|of|over)\s+(?:the\s+)?(?:last\s+24\s+hours|last\s+day|today|my\s+day|"
    r"the\s+day))?\W*$",
    re.I,
)
# Requests start with a verb. Not "do": "do I have ...?" is a question.
_DO = re.compile(
    r"^\s*(please\s+)?(open|start|launch|play|pause|resume|skip|mute|unmute|turn|set|"
    r"remind|take|save|note|create|move|rename|commit|switch|stash|run|copy|minimi[sz]e|"
    r"maximi[sz]e|focus|dim|brighten|volume|next|previous|edit|change|update|modify|cancel|"
    r"delete|remove|clear|add|schedule|reschedule|postpone|delay|snooze|push|close|lock|"
    r"raise|lower|increase|decrease|make|stop|unpause|go to)\b",
    re.I,
)
# Questions: asked, never acted on. Checked before the verbs above ("is there ...", "do I ...").
_QUESTION = re.compile(
    r"^\s*(what|what's|whats|when|when's|where|where's|who|who's|whom|whose|why|how|how's|"
    r"which|is|isn't|are|aren't|was|wasn't|were|do|does|did|don't|doesn't|didn't|have|has|"
    r"had|haven't|hasn't|am|any|should|shall i|will i|would i|could i|can i)\b",
    re.I,
)
# Words that carry nothing before a request: "Actually, edit that", "okay so open brave".
_FILLER = re.compile(
    r"^\s*(?:(?:actually|okay|ok|so|um+|uh+|er+|erm|well|and|also|then|alright|all right|"
    r"right|oh|hmm+|now|wait|sorry|listen|yeah|yes|no|hey)\b[\s,.!-]*)+",
    re.I,
)
_WAKE = re.compile(r"^\s*(hey\s+)?donna\W*\s*", re.I)
# "Can you open brave", "could you please take a screenshot", "I want you to mute": the
# request is what follows.
_POLITE = re.compile(
    r"^\s*(?:(?:can|could|would|will) you(?: please)?|please|i want you to|i'd like you to|"
    r"i would like you to|go ahead and)\s+",
    re.I,
)
# Small talk and closings, alone or a few together, answered at once by rules. "hi donna",
# "wadup" and "how are you" went to the agent, which spent 60-78 s looking at windows and
# projects for a greeting (19 Nov); "thanks, that's all" ran three project lookups (20 Nov).
_CHAT_PHRASE = (
    r"(?:hi|hello|hey|hey there|hiya|yo|sup|wassup|wadup|whats? ?up|what's up|"
    r"how are you(?: doing)?|how's it going|how is it going|how you doing|"
    r"thanks|thank you|thank you so much|thanks a lot|thanks a ton|cheers|ok|okay|"
    r"cool|great|nice|perfect|awesome|got it|bye|goodbye|good night|see you|see ya|later|"
    r"you there|are you there|that'?s all|that'?s it|that is all|that'?ll be all|"
    r"nothing else|i'?m good|all good|no thanks|no thank you|that'?s enough for now|"
    r"(?:good|nice|great|cool|awesome|lovely)\s+(?:music|song|track|one|choice|pick)|"
    r"i\s+love\s+(?:this|that)(?:\s+(?:song|track|one))?|this\s+is\s+(?:good|great|nice))"
)
_CHAT = re.compile(
    rf"^\W*{_CHAT_PHRASE}(?:\W+(?:and\s+|so\s+)?{_CHAT_PHRASE})*(?:\W+donna)?\W*$", re.I
)
# Words a request can't end on: "can you open the-" was cut off. Not "play": alone, it means
# "play my music" (ADR-084), and "play" said on its own got no answer (17 Nov).
_DANGLING = frozenset(
    {
        *("the", "a", "an", "to", "and", "or", "of", "in", "on", "at", "for", "with"),
        *("my", "your", "this", "that", "what", "which"),
        *("open", "start", "set", "turn", "take", "show", "tell"),
    }
)


def strip_wake(text: str) -> str:
    """ "Hey Donna, what did I do yesterday?" -> "what did I do yesterday?"."""
    return _WAKE.sub("", text, count=1).strip()


def normalize(text: str) -> str:
    """Without the wake word and leading filler: "Hey Donna, actually, edit that" -> "edit
    that". A bare filler ("okay", "no") is left as it is: that's the whole message."""
    t = strip_wake(text)
    stripped = _FILLER.sub("", t, count=1).strip()
    return stripped if stripped else t


def strip_polite(text: str) -> str:
    """ "Can you open brave?" -> "open brave?"."""
    return _POLITE.sub("", text, count=1).strip()


def is_question(text: str) -> bool:
    """Phrased as a question ("what's playing?", "do I have reminders?"), as `route` decides
    "ask" on purpose; not "ask" as its fallback for anything it can't place ("music please",
    "louder"), which are requests (audit B2)."""
    text = normalize(text)
    return bool(_QUESTION.match(strip_polite(text)) and not _POLITE.match(text))


def route(text: str) -> Route:
    whole = strip_wake(text)
    if _STOP.match(whole):
        return "stop"
    if _CHAT.match(whole):
        return "chat"
    text = normalize(text)
    if _BRIEFING.match(text):
        return "briefing"
    if parse_remember(text):
        return "remember"
    request = strip_polite(text)  # "can you open ..." is a request; "can I ...?" isn't
    if _QUESTION.match(request) and not _POLITE.match(text):
        return "ask"
    if _DO.match(request):
        return "do"
    return "ask"


# A question about what you did (your history), not about now or the conversation: "what did
# I do today?", "where did I leave off on X?", "how long was I on YouTube?", "how was my day?".
_MY_PAST = re.compile(
    r"\b(?:did|have|had|was|were)\s+i\b|\bi\s+(?:did|was|worked|spent|left)\b|"
    r"\bmy\s+(?:day|morning|afternoon|evening|week)\b|\bleave\s+off\b|\bleft\s+off\b",
    re.I,
)
_NOT_HISTORY = re.compile(
    r"\b(?:say|said|ask(?:ed)?\s+you|tell\s+you|told\s+you|remind)\b", re.I
)  # the conversation and reminders have their own answers


# "Summarise today", "recap yesterday", "sum up my week": a summary of your own time, said as a
# request (21 Nov: "summarise today" went to the agent, which looked in an empty project and
# said there were "no open projects for you today").
_SUMMARY = re.compile(
    r"^(?:give\s+me\s+|can\s+i\s+get\s+)?(?:a\s+)?(?:summari[sz]e|sum\s+up|recap|run\s+me\s+through|"
    r"summary\s+of|recap\s+of|rundown\s+of)\s+(?:of\s+)?(?:my\s+|the\s+)?"
    r"(?:today|yesterday|day|week|this\s+week|last\s+week|morning|afternoon|evening|"
    r"what\s+i\s+did\b.*)\W*$",
    re.I,
)


def about_my_past(text: str) -> bool:
    """Is this a question about your own past activity? Those are answered from your history
    with evidence, the same way `personal-os ask` answers them, never by the model's guess."""
    t = strip_polite(normalize(text))
    if _SUMMARY.match(t):
        return True
    return bool(_QUESTION.match(t) and _MY_PAST.search(t) and not _NOT_HISTORY.search(t))


def incomplete(text: str) -> bool:
    """Heard only part of a request: "Can you open?", "Can you open the-", "Can you?"."""
    text = strip_wake(text)
    if not text or _CHAT.match(text) or _STOP.match(text):
        return False
    if text.rstrip().endswith(("-", "—", "…")):
        return True
    words = re.findall(r"[a-z0-9']+", strip_polite(text).lower())
    if not words or re.fullmatch(r"\s*(can|could|would|will) you\W*", text, re.I):
        return True
    return len(words) <= 2 and words[-1] in _DANGLING


def chat_reply(text: str) -> str:
    t = strip_wake(text).lower()
    if re.search(r"that'?s (all|it)|that is all|that'?ll be all|nothing else|i'?m good|"
                 r"no thank|enough for now", t):  # fmt: skip
        return "Okay. I'm here if you need me."
    if re.search(
        r"\b(music|song|track|choice|pick)\b|love (this|that)|this is (good|great|nice)", t
    ):
        return "Glad you like it."  # "Good music." (27 Nov: she read out the to-dos, 37 s)
    if re.search(r"thank|cheers", t):
        return "You're welcome."
    if re.search(r"\b(bye|goodbye|good night|see you|see ya|later)\b", t):
        return "Bye."
    if re.search(r"\b(ok|okay|cool|great|nice|perfect|awesome|got it|all good)\b", t):
        return "Okay."
    if re.search(r"how are you|how's it going|how is it going|how you doing|up\b", t):
        return "All good here. What can I do for you?"
    return "Hi. What can I do for you?"


def evening(text: str) -> bool:
    return bool(re.search(r"end of|evening|wrap up|how was my day", text, re.I))
