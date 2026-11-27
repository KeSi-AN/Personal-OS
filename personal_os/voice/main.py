"""The voice process (DESIGN.md §6.5): push-to-talk, optional wake word, spoken replies.

Started by the daemon when `voice.enabled` is on. One request at a time:

    earcon -> record (Silero VAD ends the turn) -> transcribe, biased to known names
      -> fast path: rules + fuzzy names (voice/router.py) -> tool, no LLM
           near miss: decode again biased to the candidates, else "Did you mean Brave?"
      -> otherwise: briefing / remember / ask / do (the LLM, loaded on demand)
      -> short reply, spoken sentence by sentence (Piper); speaking over it stops it

Anything that needs confirming is read out and needs a spoken yes. Audio is never stored.
The last exchange is written to runtime/voice_last.json for the dashboard.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

from personal_os.config.loader import load_config
from personal_os.config.schema import Config
from personal_os.core import modes, runtime
from personal_os.core.clock import SystemClock
from personal_os.core.logging import get_logger, setup_logging
from personal_os.voice import dialogue, tts
from personal_os.voice.audio import MIC_MUTED, mic_muted
from personal_os.voice.stt import make_transcriber

_log = get_logger("voice")
LOCK = "voice.lock"
STATUS = "voice.json"
LAST = "voice_last.json"
PTT_ID = 0x5056  # "PV"
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK_V = 0x56
WM_HOTKEY = 0x0312
YES = re.compile(r"\b(yes|yeah|yep|yup|sure|confirm(ed)?|go ahead|do it|ok(ay)?|please do)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|do not|cancel|stop|wait)\b", re.I)


def is_yes(text: str) -> bool:
    return bool(YES.search(text)) and not NO.search(text)


class Voice:
    def __init__(self, cfg: Config) -> None:
        from personal_os.voice.index import LiveIndex
        from personal_os.voice.speech import Speaker

        self.cfg = cfg
        self.clock = SystemClock()
        self.speaker = Speaker(cfg.voice, cfg.data_dir)
        self.stt = make_transcriber(cfg.data_dir, cfg.voice.stt_model)
        fast = make_transcriber(cfg.data_dir, cfg.voice.stt_fast_model or cfg.voice.stt_model)
        # Heard first; the accurate model re-hears only what the fast path can't place.
        self.stt_fast = fast if cfg.voice.stt_fast_model and fast.available else self.stt
        self.engine: Any = None  # the always-on, echo-cancelled mic (voice/engine.py)
        self.recording = threading.Event()  # set while a turn is being recorded
        self.index = LiveIndex(cfg, cfg.db_path)
        self.last_audio: Any = None  # the last utterance, for a biased second decode
        self._accurate: tuple[int, str] | None = None  # (id of the audio, small.en's text)
        self.barge_frames: list[Any] = []  # what was heard while interrupting a reply
        self.turn_trigger = ""  # what started the current turn: hotkey, wake or barge
        self.asked: dict[str, str] = {}  # a "Did you mean ...?" and its answer, for the log
        self.triggers: queue.Queue[str] = queue.Queue()
        self.typed: queue.Queue[str] = queue.Queue()  # prompts typed in the popup
        self.previous: Any = None
        self.wake: Any = None  # the wake word (Vosk, as in JARVIS: voice/wake.py)
        self.stop = threading.Event()
        self.hotkey_error: str | None = None  # kept, so "ready" writes don't hide it
        self.state = "starting"
        self.turn: dict[str, Any] | None = None  # the current or last exchange, for the popup
        # The conversation so far (from the voice history, so it survives a restart).
        self.convo = dialogue.Conversation.from_history(cfg.runtime_dir)
        # A request to run next, without listening: "no, at 5 pm instead" or "I wanted X".
        self.next_request: str | None = None
        self.announced = ""  # said before an action ran: not said again after
        self.wake_dirty = False  # a press ended a rest: restart the wake word after the turn
        self.was_resting = False  # what watch_rest saw last
        self._priming = threading.Lock()  # one prime_agent at a time
        self._provider: Any = None  # the model, made on first use (provider())
        self._ended = False  # this turn ended the conversation (respond)
        self.name_fixes: list[tuple[str, str]] = []  # (heard, name), last transcript
        self._prime_stop: threading.Event | None = None  # the running prime's stop signal
        # A question asked in a typed turn ("Hold you to it? Say yes or no") waits here for
        # the next typed text instead of the mic (typed_answer_to).
        self.awaiting_typed = threading.Event()
        self.typed_answers: queue.Queue[str] = queue.Queue()
        self.primed_at = 0.0  # when the agent's prompt was last read ahead (monotonic)
        self.rest_announce = False  # say "I'm back" when the current rest runs out
        self.streamed = ""  # said while the model was still writing the reply
        self.first_said_s: float | None = None  # when that began, from the turn's start
        self.turn_t0 = time.monotonic()  # when the current turn started
        from personal_os.voice.beats import Beats

        # "One sec." before a slow lookup, made once in this voice and kept (voice/beats.py).
        self.beats = Beats(self.speaker, cfg.data_dir / "voice" / "beats")
        self.beat_said = ""  # the beat played this turn, if any (one at most)
        self.beat_thread: threading.Thread | None = None
        self.last_trace: list[str] = []  # the agent's steps this turn, for "Show log"
        # The current turn's stop signal: set by the hotkey or "Donna" while thinking or
        # speaking (then a new turn listens), by "stop talking" and the popup's Stop / Esc
        # (then nothing more happens), and by talking over a reply. Listening, the model call
        # and playback all give up when it's set.
        self.interrupt = threading.Event()
        self.stopped_by_you = False  # this turn was stopped on purpose, not cut by a new one
        self.unanswered = False  # a yes-or-no question got no answer at all this turn
        self.said_last = ""  # the last thing she said aloud
        self.bridge: Any = None  # the mic, tapped from the wake word until the recording
        self.last_listen: dict[str, Any] = {}  # the last recording's length and loudness
        from personal_os.voice.duck import Ducker

        # Music and videos turned down for a conversation, so she hears you over them.
        self.ducker = Ducker(cfg.runtime_dir, cfg.voice.duck)

    # --- status ---------------------------------------------------------------------------

    def write_status(self, state: str, **extra: Any) -> None:
        from personal_os.voice import wake

        self.state = state
        data = {
            "state": state,
            "pid": __import__("os").getpid(),
            "wake_enabled": self.cfg.voice.wake_word_enabled,
            "wake_model": wake.available(self.cfg.data_dir),
            "tts": self.cfg.voice.tts,
            "last_voice": self.speaker.last_voice,
            "stt_ready": self.stt.available,
            "stt_first": self.stt_fast.name,
            "wake_listening": self.wake is not None,
            **({"audio": self.engine.describe()} if self.engine is not None else {}),
            **({"wake_last": self.wake.last} if self.wake is not None and self.wake.last else {}),
            **({"error": self.hotkey_error} if self.hotkey_error else {}),
            **extra,
        }
        if self.turn is not None:
            data["turn"] = dict(self.turn)
        try:
            runtime.write_json_atomic(self.cfg.runtime_dir / STATUS, data)
        except OSError as exc:  # a status that can't be written never stops a turn
            _log.warning("voice status not written", extra={"error": type(exc).__name__})

    def turn_update(self, **fields: Any) -> None:
        """Change the current turn and publish it at once (the popup polls the status file)."""
        if self.turn is None:
            return
        self.turn.update(fields)
        self.write_status(self.state)

    # --- listening ------------------------------------------------------------------------------

    def hotkey_loop(self, registered: threading.Event) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ok = user32.RegisterHotKey(
            None, PTT_ID, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_V
        )
        if not ok:
            self.hotkey_error = "Ctrl+Alt+Shift+V is taken by another app"
            _log.warning("push-to-talk hotkey taken")
        registered.set()
        if not ok:
            return
        msg = wintypes.MSG()
        try:
            while not self.stop.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == PTT_ID:
                    self.pressed("hotkey")
        finally:
            user32.UnregisterHotKey(None, PTT_ID)

    def pressed(self, trigger: str) -> None:
        """A press (or the wake word). While listening it's ignored (you're already being
        heard). While thinking or speaking it cuts the reply short and starts a new listen.
        At most one press waits, so presses never pile up and fire later."""
        if self.state == "listening":
            return
        if trigger == "hotkey":  # the hotkey or the island's Talk button: awake again
            from personal_os.voice import rest

            if rest.end_rest(self.cfg.runtime_dir):
                _log.info("rest ended by a press")
                self.wake_dirty = True  # the wake word comes back after this turn
                self.rest_announce = self.was_resting = False  # no "I'm back": you're here
        elif self.resting():
            return  # the wake word heard while resting (it was just stopping): ignored
        if self.state in ("thinking", "speaking"):
            self.interrupt.set()
        if self.triggers.empty():
            self.triggers.put(trigger)

    def start_engine(self) -> None:
        """The always-on mic with echo cancelling, for the wake word, barge-in and recording.
        If it can't start (no microphone), voice falls back to opening the mic per turn."""
        from personal_os.voice.engine import AudioEngine

        try:
            engine = AudioEngine(echo_cancel=self.cfg.voice.echo_cancel)
            engine.start()
            self.engine = engine
            _log.info("audio engine", extra={"fields": engine.describe()})
        except Exception as exc:
            self.engine = None
            _log.warning("audio engine not started", extra={"fields": {"error": str(exc)[:200]}})

    def _woke(self, preroll: list[Any]) -> None:
        """The wake word was heard: listen, starting from the beginning of that sentence, so
        "Donna, open Brave" in one breath keeps "open Brave". Mid-reply, it stops the reply.
        The mic is tapped from the wake word's last frame at once: the turn takes a moment to
        start (a beep, music turned down, the island), and what you said meanwhile was lost
        ("Donna, open Brave" heard as "break")."""
        if self.state == "speaking" and "donna" in self.said_last.lower():
            return  # her own reply said her name ("I'm Donna"): not you
        if self.state != "listening":
            self.open_bridge(getattr(self.wake, "heard_until", None))
        self.barge_frames = preroll
        self.pressed("wake")

    def open_bridge(self, since: float | None) -> None:
        """Start buffering the mic now (from `since`), for the recording about to start."""
        if self.engine is None:
            return
        self.close_bridge()
        try:
            self.bridge = self.engine.tap(since)
        except Exception:
            self.bridge = None

    def close_bridge(self) -> None:
        q, self.bridge = getattr(self, "bridge", None), None
        if q is not None and self.engine is not None:
            with contextlib.suppress(Exception):
                self.engine.untap(q)

    def _stop_talking(self) -> None:
        """ "Stop talking" / "be quiet" while she's thinking or talking: stop, don't listen."""
        self.cancel_turn()

    def cancel_turn(self) -> None:
        """Stop this turn wherever it is (listening, thinking, speaking): the model call is
        hung up, playback stops, nothing queued runs, and no follow-up is listened for."""
        self.stopped_by_you = True
        self.next_request = None
        self.interrupt.set()

    def watch_stop(self) -> None:
        """The popup's Stop button and Esc, its typed prompts and its Talk button: request
        files in the runtime folder."""
        while not self.stop.is_set():
            if take_stop(self.cfg.runtime_dir) and self.state in ACTIVE:
                _log.info("stopped from the popup")
                self.cancel_turn()
            asked = take_ask(self.cfg.runtime_dir)
            if asked is not None:
                self.from_popup(asked)
            self.stop.wait(0.15)

    def from_popup(self, asked: dict[str, Any]) -> None:
        """A typed prompt replaces whatever is going on (a follow-up listen, a reply being
        said), as a press does; only the newest one waits. Talk is the push-to-talk key."""
        if "text" not in asked:
            self.pressed("hotkey")
            return
        if self.awaiting_typed.is_set():  # it answers the question asked in a typed turn
            self.typed_answers.put(str(asked["text"]))
            return
        with contextlib.suppress(queue.Empty):
            while True:
                self.typed.get_nowait()  # an older typed prompt not yet taken: superseded
        self.typed.put(asked["text"])
        if self.state in ACTIVE:
            self.interrupt.set()
        if self.triggers.empty():
            self.triggers.put("typed")

    def sync_wake(self) -> None:
        """Start or stop the wake word (Vosk, as in JARVIS) to match the (re-read) config."""
        from personal_os.voice import wake

        v = self.cfg.voice
        mode_wake = modes.effects(self.cfg.runtime_dir).wake_word  # gaming: off; chill: on
        enabled = v.wake_word_enabled if mode_wake is None else mode_wake
        # Resting ("take 10"): nothing she hears starts a turn, the wake word included.
        want = enabled and wake.available(self.cfg.data_dir) and not self.resting()
        if want and self.wake is None:
            try:
                self.wake = wake.VoskWake(
                    self.cfg.data_dir, list(v.wake_words), on_wake=self._woke,
                    on_stop=self._stop_talking, busy=self.recording.is_set,
                    speaking=lambda: self.state in ("speaking", "thinking"), engine=self.engine,
                    use_grammar=v.wake_grammar,
                )  # fmt: skip
                self.wake.start()
            except Exception as exc:
                self.wake = None
                _log.warning("wake word not started", extra={"fields": {"error": str(exc)[:200]}})
        elif not want and self.wake is not None:
            self.wake.close()
            self.wake = None

    def listen(
        self,
        preroll: list[Any] | None = None,
        start_timeout_s: float | None = None,
        *,
        wake: bool = False,
    ) -> str:
        """Record one turn and transcribe it. If what was said is clearly unfinished ("open
        ..."), keep listening a moment for the rest instead of acting on half a sentence.
        `wake`: the recording starts with the wake word, so Whisper is told the name."""
        import numpy as np

        from personal_os.actions.reminder_parse import needs_more
        from personal_os.context.route import incomplete
        from personal_os.voice.audio import START_TIMEOUT_S, record_from_engine, record_utterance

        v = self.cfg.voice

        def stopped() -> bool:  # voice shutting down, or this turn stopped (Esc, "stop")
            return self.stop.is_set() or self.interrupt.is_set()

        # One tap on the mic for the whole of this listen (the wake word's, if it opened one):
        # it keeps filling while a part is transcribed, so a second part ("Donna" ... "open
        # Brave", "Play" ... "Alakalova") carries on from exactly where the first stopped.
        # Opening a new one after transcribing lost what was said meanwhile.
        tap = None
        if self.engine is not None:
            tap = (self.bridge if preroll else None) or self.engine.tap()
            self.bridge = None
        levels: list[float] = []
        parts = 0

        def record(first: Any, timeout: float) -> Any:
            nonlocal parts
            parts += 1
            if self.engine is not None:  # echo-cancelled: a reply still fading isn't you
                return record_from_engine(
                    self.engine, stopped, floor=v.mic_floor, silence_ms=v.vad_silence_ms,
                    preroll=first or (), start_timeout_s=timeout, tap=tap, levels=levels,
                )  # fmt: skip
            return record_utterance(
                stopped, floor=v.mic_floor, silence_ms=v.vad_silence_ms,
                preroll=first or (), start_timeout_s=timeout, levels=levels,
            )  # fmt: skip

        self.recording.set()  # the wake word rests while a request is recorded
        audio = None
        try:
            audio = record(preroll, start_timeout_s or START_TIMEOUT_S)
            if audio is None:
                return ""
            text = self.transcribe(audio, wake=wake)
            # Only "Donna" so far: the request comes after a breath. Carry on listening.
            if wake and text and not _without_wake(text):
                more = record(None, START_TIMEOUT_S)
                if more is not None:
                    audio = np.concatenate([audio, more])
                    text = self.transcribe(audio, wake=wake)
            # Cut off ("open the-"), or a reminder whose message hasn't come yet ("remind me
            # in a minute ... to stretch"): a pause isn't the end, so listen a moment more.
            if incomplete(text) or needs_more(text):
                more = record(None, 2.5)
                if more is not None:
                    audio = np.concatenate([audio, more])
                    text = self.transcribe(audio, wake=wake)
        finally:
            if tap is not None:
                self.engine.untap(tap)
            self.recording.clear()
            self.last_audio = audio
            # Numbers only, for `voice log`: how much was recorded, how loud, in how many parts.
            self.last_listen = {
                "s": round(len(audio) / 16_000, 1) if audio is not None else 0.0,
                "peak": round(max(levels), 4) if levels else 0.0,
                "parts": parts,
            }
        return text

    def transcribe(self, audio: Any, *, accurate: bool = False, wake: bool = False) -> str:
        """`wake`: the audio starts with the wake word. Whisper is NOT told her name: given
        "Hey Donna," as a prompt it took the name as already said and left it out ("Open
        calculator."), so real requests were thrown away as having no wake word (16 Nov).
        Its sound-alikes ("Don't know", "Done up") are recognised instead (_WAKE_ONLY)."""
        model = self.stt if accurate else self.stt_fast
        if not self.cfg.voice.stt_hints:  # as in JARVIS: no prompt, just English
            return self.own_names(model.transcribe(audio))
        names = self.index.current().names_for_hints(40)
        vocabulary = self.vocabulary(names)
        heard = model.transcribe(audio, vocabulary=vocabulary, hotwords=", ".join(names[:25]))
        return self.own_names(heard)

    def own_names(self, heard: str) -> str:
        """Your project, folder and app names put back where Whisper wrote a sound-alike
        ("Shapa" for shop-app: voice/names.py). What was changed is kept for the history."""
        from personal_os.voice import names

        fixed, self.name_fixes = names.correct(heard, self.index.current().names_for_hints(120))
        if self.name_fixes:
            _log.info("names corrected", extra={"fields": {"n": len(self.name_fixes)}})
        return fixed

    def accurate_text(self) -> str | None:
        """The last utterance as the accurate model hears it (once per utterance), or None
        when there's no audio or the fast model already is the accurate one."""
        if self.last_audio is None or self.stt_fast is self.stt:
            return None
        key = id(self.last_audio)
        if self._accurate is None or self._accurate[0] != key:
            self._accurate = (key, self.transcribe(self.last_audio, accurate=True))
        return self._accurate[1]

    def vocabulary(self, names: list[str] | None = None) -> str:
        """A prompt of names that exist here, so "open brave" isn't heard as "open brat". Never
        her own name: told "Donna", Whisper takes it as already said and leaves it out of a
        wake turn, which is then thrown away as having no wake word (16 Nov)."""
        if names is None:
            names = self.index.current().names_for_hints(40)
        names = [n for n in names if n.strip().lower() not in ("donna", "hey donna")]
        return "Open " + ", ".join(names) + "."

    # --- handling --------------------------------------------------------------------------------

    def beat(self) -> None:
        """Say a beat ("One sec.") now, on its own thread, so the slow work starts at once:
        one per turn at most, and only while nothing has been said this turn."""
        if (
            not self.cfg.voice.beats or self.beat_said or self.announced or self.streamed
            or self.interrupt.is_set() or self.speaker.player.playing.is_set()
        ):  # fmt: skip
            return
        picked = self.beats.pick()
        if picked is None:
            return  # not made yet (the first minute after setup): silence, as before
        phrase, audio, rate = picked
        self.beat_said = phrase

        def play() -> None:
            try:
                self.speaker.player.play(audio, rate, self.interrupt)
            except Exception as exc:  # no beat is better than a failed turn
                _log.warning("beat failed", extra={"fields": {"exc_type": type(exc).__name__}})

        self.beat_thread = threading.Thread(target=play, name="pos-beat", daemon=True)
        self.beat_thread.start()

    def finish_beat(self) -> None:
        """Speech waits for a beat still playing, so the two never overlap."""
        if self.beat_thread is not None:
            self.beat_thread.join(timeout=3)
            self.beat_thread = None

    def say(self, text: str) -> None:
        """Speak, stoppable: by the hotkey, "Donna", "stop talking", the popup, or by talking
        over it (voice.barge_in = voice). A reply to a turn that itself began by talking over
        a reply isn't stopped by just any speech (the wake word and the rest still work), so
        her own voice leaking past the echo canceller can never keep her answering herself
        (seen: "I'm here to help" heard back as "I'm here", answered, heard again...)."""
        self.finish_beat()
        self.said_last = text  # what a "barge-in" is compared with: was it her own voice?
        try:
            clean = self.engine is not None and self.engine.aec_active
            by_voice = self.cfg.voice.barge_in == "voice" and self.turn_trigger != "barge"
            if by_voice and clean:
                from personal_os.voice.bargein import CleanBargeIn

                with CleanBargeIn(
                    self.engine, self._barged, floor=self.cfg.voice.mic_floor,
                    playing=self.speaker.player.playing.is_set,
                ):  # fmt: skip
                    self.speaker.say(text, interrupt=self.interrupt)
            elif by_voice:
                from personal_os.voice.bargein import BargeIn

                with BargeIn(self.speaker.player, self._barged, floor=self.cfg.voice.mic_floor):
                    self.speaker.say(text, interrupt=self.interrupt)
            else:
                self.speaker.say(text, interrupt=self.interrupt)
        except tts.TTSError:
            _log.warning("no voice could speak")

    def _barged(self, frames: list[Any]) -> None:
        """You spoke over a reply: stop it and listen, starting from what was already heard."""
        self.barge_frames = frames
        self.interrupt.set()
        if self.triggers.empty():
            self.triggers.put("barge")

    # --- fast path ---------------------------------------------------------------------------

    def sync_island(self) -> None:
        """Keep the island (the pill at the top of the screen) running while it's wanted."""
        from personal_os.interfaces import island

        if not island.wanted(self.cfg) or not modes.effects(self.cfg.runtime_dir).popup:
            return
        try:
            island.launch(self.cfg)
        except Exception as exc:
            _log.warning("island not started", extra={"error": type(exc).__name__})

    def take_rest(self, minutes: int, *, announce: bool = False) -> str:
        """Listening on hold for `minutes`: the wake word stops and no follow-up is listened
        for, until the hotkey or the island's Talk button (or the time running out).
        `announce`: say "I'm back" when it runs out ("... and remind me once you're ready")."""
        from personal_os.voice import rest

        rest.start(self.cfg.runtime_dir, minutes, announce=announce)
        self.sync_wake()
        _log.info("resting", extra={"fields": {"minutes": minutes, "announce": announce}})
        return rest.reply(minutes, announce)

    def watch_rest(self) -> None:
        """Once a second while idle: a rest that ran out brings the wake word back now (not at
        the next 10 s check), and says "I'm back" if that was asked for. A rest ended by a
        press says nothing (you're already talking to her). It also sees a rest the agent's
        take_rest tool started, which writes the same file."""
        from personal_os.voice import rest

        rt = self.cfg.runtime_dir
        now_resting = rest.resting(rt)
        if now_resting:
            self.rest_announce = rest.announces(rt)
            if self.wake is not None:
                self.sync_wake()  # started outside a turn of ours: stop listening now
        elif self.was_resting:
            self.sync_wake()
            if self.rest_announce:
                self.rest_announce = False
                self.say(rest.BACK)
        self.was_resting = now_resting

    def several(self, text: str) -> str | None:
        """Several requests in one sentence ("pause the music and take 10", "remind me in 5
        minutes to stretch, then take 5"), when every part is one the rules handle on its own:
        each is done in the order said, and the replies are joined. None otherwise (the whole
        sentence goes on, to the agent if no rule takes it), so a reminder's own "and"
        ("remind me to call mum and dad") is never split."""
        from personal_os.actions import music
        from personal_os.voice import rest, router

        said = split_requests(text)
        parts, later = rest.plan_parts(music.open_then_play(said))
        note = rest.later_reply(later) if later else ""
        if len(said) >= 2 and len(parts) == 1:
            # "open youtube music and play X there": one request; "take 5, pause media when
            # you're back": the rest now, and a word about what can't wait for later.
            one = self.fast(parts[0])
            return " ".join(x for x in (one, note) if x) if one is not None else None
        if len(parts) < 2:
            return None
        index, threshold = self.index.current(), self.cfg.voice.router_threshold
        whole = router.route(text, index, threshold=threshold)
        if whole is not None and whole.sure:
            return None  # one command after all ("turn it up and down"? the router knows)
        for part in parts:
            if not handled_by_rules(part, index, threshold):
                return None
        replies = [self.fast(part) for part in parts]
        _log.info("several requests", extra={"fields": {"parts": len(parts)}})
        return " ".join(r for r in [*replies, note] if r) or None

    def resting(self) -> bool:
        from personal_os.voice import rest

        return rest.resting(self.cfg.runtime_dir)

    def fast(self, text: str) -> str | None:
        """A command the router can run without the LLM; the reply to say, or None."""
        from personal_os.core import nudge
        from personal_os.voice import rest, router

        rt, now = self.cfg.runtime_dir, self.clock.now()
        nudged = nudge.recent(rt, now)
        snooze = nudge.parse(text) if nudged else None
        if snooze is not None:  # "snooze", "5 more minutes", right after a work-mode nudge
            nudge.snooze(rt, snooze, now)
            return nudge.reply(snooze)
        minutes = rest.parse(text)
        if minutes is not None:  # "take 10", "rest up for 20 minutes" (ADR-085)
            if nudged:  # "take 5" to a nudge means leave me be for 5, too
                nudge.snooze(rt, minutes, now)
            return self.take_rest(minutes, announce=rest.tell_when_back(text))
        both = self.several(text)
        if both is not None:  # "pause the music and take 10": each part by rules, in order
            return both
        shown = self.show_page(text)
        if shown is not None:
            return shown
        reminder = self.reminder(text)
        if reminder is not None:
            return reminder
        song = self.play_song(text)
        if song is not None:
            return song
        threshold = self.cfg.voice.router_threshold
        intent = router.route(text, self.index.current(), threshold=threshold)
        if intent is None or not intent.sure:
            # The fast model may have misheard ("follow you up"): the accurate one re-hears it.
            better = self.accurate_text()
            if better and better != text:
                again = router.route(better, self.index.current(), threshold=threshold)
                if again is not None and (again.sure or intent is None):
                    intent = again
        if intent is None:
            return None
        if not intent.sure and self.last_audio is not None:
            # A near miss ("open brat"): decode the same audio again, biased to the candidates.
            phrases = [intent.phrase(g.entry) for g in intent.guesses]
            rechecked = self.stt.recheck(self.last_audio, phrases)
            second = router.route(rechecked, self.index.current(), threshold=threshold)
            if second is not None and router.confirms(second, intent):
                intent = second
        asks = 0
        while not intent.sure:
            if asks == dialogue.MAX_ASKS:
                return "I still couldn't tell which one, so I left it."
            asks += 1
            answer = self.ask_aloud(intent.question)
            self.asked = {"question": intent.question, "answer": answer or "(nothing)"}
            if not answer:
                return "I didn't hear an answer, so I left it."
            reading = dialogue.understand(
                answer, intent, self.index.current(), threshold=threshold,
                classify=self.classifier(),
            )  # fmt: skip
            self.asked["understood"] = reading.kind + (" (model)" if reading.by_model else "")
            if reading.kind in ("choose", "correct") and reading.intent is not None:
                intent = reading.intent  # may itself be unsure: then it asks about that
            elif reading.kind == "new":
                self.next_request = reading.text  # handled right after, as its own request
                return ""
            elif reading.kind == "cancel":
                return "Okay, I'll leave it."
            else:
                intent = router.Intent(
                    [], "", guesses=intent.guesses, verb=intent.verb, build=intent.build,
                    question="Sorry, which one? " + intent.question,
                )  # fmt: skip
        return self.run_intent(intent, text)

    def play_song(self, text: str) -> str | None:
        """ "Play blood sport by sleep token": play_media by rules (actions/music.py), from
        your music source unless your words name another. None when it isn't a song by name."""
        from personal_os.actions import music

        song = music.song_request(text)
        if song is None:
            return None
        query, site = song
        return self.run_tool("play_media", {"query": query, "site": site}, text)

    def clearly_a_request(self, text: str) -> bool:
        """Something you'd only say to her ("open calculator", "show my projects"): never
        thrown away as a false wake, even when the transcript lost the name."""
        from personal_os.context.route import route
        from personal_os.interfaces.island_logic import page_request
        from personal_os.voice import router

        if page_request(text):
            return True
        intent = router.route(text, self.index.current(), threshold=self.cfg.voice.router_threshold)
        if intent is not None and (intent.sure or intent.guesses):
            return True
        return route(text) in ("do", "briefing", "remember")

    def show_page(self, text: str) -> str | None:
        """ "Show my projects", "show today", "hide the island": the island opens on that
        page (or closes). None when it isn't one of these, or there's no island."""
        from personal_os.interfaces import island
        from personal_os.interfaces.island_logic import PAGE_REPLIES, page_request

        if not island.wanted(self.cfg):
            return None
        page = page_request(text)
        if page is None:
            return None
        island.request_page(self.cfg.runtime_dir, page)
        return PAGE_REPLIES[page]

    def ask_aloud(self, question: str, *, shown: str | None = None) -> str:
        """Ask (on screen as it's said), then beep, so it's clear it's waiting for you."""
        shown = shown or question
        self.show("speaking", question=shown)
        self.say(question)
        if self.interrupt.is_set():
            return ""
        if self.turn_trigger == "typed":
            # You typed the request, so the answer is typed too. It used to listen on the mic:
            # your typed "yes" came as a new request and the question counted as declined
            # (19 Nov).
            return self.typed_answer_to(shown)
        self.show("listening", question=shown)
        self.speaker.earcon("listen")
        answer = self.listen()
        self.show("thinking", question="")
        return answer

    def typed_answer_to(self, shown: str, timeout_s: float | None = None) -> str:
        """The next thing typed in the island or popup, as the answer to `shown` ("" after
        `timeout_s`, TYPED_ANSWER_S by default, or if the turn is stopped)."""
        timeout_s = TYPED_ANSWER_S if timeout_s is None else timeout_s
        with contextlib.suppress(queue.Empty):
            while True:
                self.typed_answers.get_nowait()  # an old answer never answers a new question
        self.show("listening", question=f"{shown} (type your answer)")
        self.awaiting_typed.set()
        try:
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline and not self.interrupt.is_set():
                with contextlib.suppress(queue.Empty):
                    return self.typed_answers.get(timeout=0.2)
            return ""
        finally:
            self.awaiting_typed.clear()
            self.show("thinking", question="")

    def show(self, state: str, **fields: Any) -> None:
        """Put the turn in `state` with these fields, on screen at once."""
        if self.turn is not None:
            self.turn.update(fields, state=state)
        self.write_status(state)

    def classifier(self) -> Any:
        """The local model, for answers the rules can't place (None if it's off)."""
        provider = self.provider()
        if provider is None:
            return None
        return dialogue.model_classifier(
            provider, self.index.current(), threshold=self.cfg.voice.router_threshold
        )

    def wait_for_popup(self, reply: str) -> None:
        """Speak only once the popup shows this reply (at most a moment: a slow or missing
        popup never holds voice up for long)."""
        if not self.cfg.voice.popup or self.turn is None:
            return
        from personal_os.interfaces import popup

        rt = self.cfg.runtime_dir
        if popup.is_open(rt):
            limit = 0.6
        elif popup.recently_launched(rt):
            limit = 2.0  # still starting up: worth a little wait on the first turn
        else:
            return
        key = popup.reply_key(str(self.turn.get("id", "")), reply)
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            if (runtime.read_json(rt / popup.SEEN) or {}).get("key") == key:
                return
            time.sleep(0.04)

    def announce(self, text: str) -> None:
        """Say what's about to happen ("Playing Circles."), shown first, before doing it."""
        if not text or self.turn is None:
            return
        self.turn.update(reply=text, state="speaking")
        self.write_status("speaking")
        self.wait_for_popup(text)
        self.say(text)
        self.announced = text
        self.turn["state"] = "thinking"
        self.write_status("thinking")

    def media_in_browser(self, intent: Any, text: str) -> str | None:
        """Play, pause, stop, next, previous: the music in your browser tab when the browser
        is connected (the Windows media key toggles whichever player Windows picks). None to
        use the media key instead (no browser, or nothing playable in it)."""
        if len(intent.calls) != 1 or intent.calls[0][0] != "media":
            return None
        key = intent.calls[0][1].get("action")
        action = {"play_pause": intent.verb if intent.verb in ("play", "pause") else "toggle",
                  "next": "next", "previous": "previous"}.get(key)  # fmt: skip
        if action is None:
            return None
        music = self.music_control(action, text)
        if music is not None:
            return music
        from personal_os.browser import control

        if not control.connected(self.cfg.runtime_dir):
            return None
        said = {"play": "Playing.", "pause": "Pausing.", "toggle": "Okay.", "next": "Next.",
                "previous": "Previous."}[action]  # fmt: skip
        self.announce(said)
        reply = self.run_tool("browser_media", {"action": action}, text, ack=False)
        return None if reply.startswith("I couldn't") else said

    def music_control(self, action: str, text: str) -> str | None:
        """ "Play music", "pause", "next song": your music source only (config [music],
        ADR-084), never the media key, which toggles whatever Windows picks (a lecture in
        another tab). None when the source is "any" or it's about a video ("pause the video"),
        which stay with the browser tab or the media key as before."""
        if self.cfg.music.source == "any" or re.search(r"\bvideo\b", text, re.I):
            return None
        reply = self.run_tool("music", {"action": action}, text)
        return reply.removeprefix("I couldn't: ")  # "Nothing's playing on YouTube Music."

    def run_intent(self, intent: Any, text: str) -> str:
        from personal_os.actions.base import Origin
        from personal_os.storage.db import open_db

        if not intent.calls:
            return str(intent.reply)
        tab_reply = self.media_in_browser(intent, text)
        if tab_reply is not None:
            return tab_reply
        if intent.reply and intent.reply != self.announced:
            self.announce(str(intent.reply))  # "Opening Brave." before it opens
        else:
            self.speaker.earcon("ack")  # heard and understood, before the tool runs
        conn = open_db(self.cfg.db_path)
        try:
            ex = self.executor(conn)
            outcomes = [
                ex.request(tool, args, origin=Origin.USER, request_text=text)
                for tool, args in intent.calls
            ]
        finally:
            conn.close()
        failed = [o for o in outcomes if not o.ok]
        if not failed:
            return str(intent.reply)
        why = str(failed[0].message).split(":")[-1].strip().rstrip(".")
        return f"I couldn't. {why}."

    def executor(self, conn: Any, provider: Any = None) -> Any:
        from personal_os.actions.desktop import default_desktop
        from personal_os.actions.executor import Executor
        from personal_os.actions.tools import build_registry

        made: list[Any] = []
        ex = Executor(
            self.cfg, conn, self.clock, build_registry(self.cfg), default_desktop(),
            lambda prompt: self.confirm(prompt, made[0] if made else None), provider=provider,
        )  # fmt: skip
        made.append(ex)
        ex.stop_signal = self.interrupt  # "stop" stops a running action too (a slow browser)
        return ex

    def confirm(self, prompt: str, ex: Any = None) -> bool:
        """A spoken yes or no before an action, asked in plain words ("Open VS Code?") and
        shown in the popup while it's asked."""
        if self.interrupt.is_set():
            return False
        pending = getattr(ex, "pending", None)
        question = confirm_question(pending) if pending else question_from_prompt(prompt)
        shown = question
        if pending and pending.get("tainted"):
            shown += " (This comes from earlier in the conversation, or something read.)"
        answer = self.ask_aloud(f"{question} Say yes or no.", shown=shown)
        if self.interrupt.is_set():
            return False
        if not answer.strip():
            # Silence isn't a "no": say so, rather than report "you declined" afterwards.
            self.unanswered = True
            return False
        verdict, change = dialogue.yes_no(answer)
        if verdict == "amend":
            self.next_request = change
            self.say("Okay, changing it.")
            return False
        self.say("Okay." if verdict == "yes" else "Not doing it.")
        return verdict == "yes"

    def reminder(self, text: str) -> str | None:
        """Set, change or cancel a reminder by rules (actions/reminder_parse.py), asking for
        a missing message or time instead of guessing. None if this isn't about reminders."""
        from personal_os.actions import reminder_parse

        recent = any(
            "remind" in x.heard.lower() or "remind" in x.reply.lower()
            for x in self.convo.recent()[-2:]
        )
        r = reminder_parse.parse(text, allow_pronoun=recent)
        if r is None:
            return None
        if r.missing == "what":
            answer = self.ask_aloud("What should I remind you about?")
            r.text = reminder_parse.message_from(answer)
            if not r.text:
                return "Okay, no reminder."
        if r.missing == "when":
            answer = self.ask_aloud(f"When should I remind you to {r.text}?")
            r.minutes, r.at = reminder_parse.time_from(answer)
            if r.missing:
                return "I didn't catch a time, so I didn't set it."
        return self.run_tool(r.tool, r.args(), text)

    def run_tool(self, tool: str, args: dict[str, Any], text: str, *, ack: bool = True) -> str:
        """One tool you asked for directly, through the executor (policy, audit log, undo);
        the reply is what it did, in its own words."""
        from personal_os.actions.base import Origin
        from personal_os.storage.db import open_db

        if ack:
            self.speaker.earcon("ack")
        conn = open_db(self.cfg.db_path)
        try:
            out = self.executor(conn).request(tool, args, origin=Origin.USER, request_text=text)
        finally:
            conn.close()
        if out.ok:
            return str(out.message).rstrip(".") + "."
        why = str(out.message).split(":")[-1].strip().rstrip(".?")
        return f"I couldn't: {why}."

    def handle(self, text: str) -> str:
        from personal_os.context.route import (
            about_my_past,
            chat_reply,
            evening,
            normalize,
            route,
            strip_polite,
        )
        from personal_os.storage.db import open_db

        kind = route(text)
        request = normalize(text)
        if kind == "stop":
            tts.stop()
            return ""
        if kind == "chat":
            return chat_reply(text)
        if kind == "do":
            request = strip_polite(request)
        conn = open_db(self.cfg.db_path)
        try:
            if kind == "briefing":
                from personal_os.context import briefing

                b = briefing.build(
                    conn,
                    self.clock,
                    "evening" if evening(request) else "morning",
                    google=google_client(self.cfg),
                )
                return f"{b.title}. " + " ".join(b.lines)
            if kind == "remember":
                from personal_os.context import memory

                fact = memory.parse_remember(request) or request
                self.say(f"Remember that {fact}? Say yes or no.")
                verdict, change = dialogue.yes_no(self.listen())
                if verdict == "yes":
                    memory.add(conn, self.clock, fact, "voice")
                    return "Remembered."
                if verdict == "amend":
                    self.next_request = change
                    return ""
                return "I won't remember it."
            from personal_os.projects import brief

            project = brief.answer(conn, request, self.clock.now())
            if project is not None:  # "what is X", "catch me up on X": its brief, instantly
                if self.turn is not None and project[1]:
                    self.turn["details"] = project[1]
                return project[0]
            if kind == "ask" and about_my_past(request):
                return self.recall(conn, request)  # the same answer `personal-os ask` gives
            if self.cfg.agent.enabled and self.provider() is not None:
                return self.agent(conn, request)  # conversation, questions and actions alike
            if kind == "do":
                return self.do(conn, request)
            from personal_os.context.ask import ask

            if not self.convo.active():
                self.previous = None  # "and yesterday?" means nothing after a long gap
            answer = ask(conn, self.provider(), request, self.clock.now(), previous=self.previous)
            self.previous = answer.question
            self.save_last(request, answer.text, [x.render() for x in answer.cited()])
            return " ".join(s for s, _ in answer.sentences)
        finally:
            conn.close()

    def recall(self, conn: Any, request: str) -> str:
        """A question about your own history ("what did I do today?"): answered from your
        activity with evidence, exactly as `personal-os ask` answers it, with the evidence in
        the popup. The agent once answered this from what's open now instead."""
        from personal_os.context.ask import ask

        if not self.convo.active():
            self.previous = None  # "and yesterday?" means nothing after a long gap
        self.beat()  # a cited answer takes a few seconds
        answer = ask(conn, self.provider(), request, self.clock.now(), previous=self.previous)
        self.prime_agent()  # recall's own prompt replaced the agent's: read it again now
        self.previous = answer.question
        evidence = [x.render() for x in answer.cited()]
        self.save_last(request, answer.text, evidence)
        if self.turn is not None and evidence:
            self.turn["details"] = "\n".join(evidence)[:4000]
        return " ".join(s for s, _ in answer.sentences)

    def agent(self, conn: Any, request: str) -> str:
        """Donna as one assistant (docs/AGENT.md): she decides whether to answer, look
        something up or act, using the same tools and policy as everything else."""
        from personal_os.actions import agent

        provider = self.provider()
        ex = self.executor(conn, provider)
        context = self.convo.for_planner()
        early = SentenceSpeaker(self) if self.cfg.voice.speak_while_writing else None
        try:
            result = agent.respond(
                request, ex, provider, context=context, announce=self.announce,
                cancelled=self.interrupt.is_set,
                progress=lambda note: self.turn_update(progress=note),
                max_steps=min(self.cfg.agent.max_steps, VOICE_MAX_STEPS),
                on_sentence=early.add if early is not None else None,
                before_tool=lambda tool: self.beat() if tool in SLOW_TOOLS else None,
            )  # fmt: skip
        finally:
            if early is not None:
                early.close()  # what's queued is said before the rest of the turn
                self.streamed, self.first_said_s = early.said, early.first_s
        self.last_trace = result.trace[:40]
        if self.turn is not None and result.details:
            self.turn["details"] = result.details  # the popup shows it in full
        acted = [o for o in result.outcomes if o.tool in agent.ANNOUNCED]
        if self.announced and acted and all(o.ok for o in acted):
            self.announced = result.reply  # said up front; the popup shows the full reply
            self.turn_update(reply=result.reply)
        return result.reply

    def do(self, conn: Any, request: str) -> str:
        from personal_os.actions.planner import run_request

        provider = self.provider()
        if provider is None:
            return "The local model is turned off, so I can't plan actions."
        ex = self.executor(conn, provider)
        # The conversation only when this request points back at it ("it", "instead"): a
        # self-contained request is planned on its own words alone.
        context = self.convo.for_planner()
        report = run_request(request, ex, provider, context=context)
        if report.error:
            return "I couldn't do that. " + (
                "The kill switch is on." if "kill" in report.error else ""
            )
        done = [o for o in report.outcomes if o.ok]
        if not report.outcomes:
            return report.reply or "There's nothing I can do for that."
        if len(done) == len(report.outcomes):
            # Say what actually happened ("I'll remind you at Wed 16:34"), not just "done".
            return " ".join(o.message.rstrip(".") + "." for o in done)
        return f"Done {len(done)} of {len(report.outcomes)} steps."

    def provider(self) -> Any:
        """The model, made once and kept: what it learns (that all layers on the GPU didn't
        fit, so Ollama should choose) was lost on every call when it was made per call, and
        each turn then failed a full-GPU load first (audit B3)."""
        if not self.cfg.llm.enabled:
            return None
        if self._provider is None:
            from personal_os.llm import make_provider

            self._provider = make_provider(self.cfg.llm)
            with contextlib.suppress(AttributeError):
                # "stop" hangs up a model call mid-answer (Ollama's client streams then).
                self._provider.cancel = self.interrupt
        return self._provider

    def save_last(self, question: str, answer: str, evidence: list[str]) -> None:
        runtime.write_json_atomic(
            self.cfg.runtime_dir / LAST,
            {
                "at": self.clock.now().isoformat(),
                "question": question,
                "answer": answer,
                "evidence": evidence[:12],
            },
        )

    # --- main loop ---------------------------------------------------------------------------

    def run(self) -> None:
        registered = threading.Event()
        threading.Thread(
            target=self.hotkey_loop, args=(registered,), name="pos-ptt", daemon=True
        ).start()
        registered.wait(5)  # "ready" only once the hotkey is (or failed to be) registered
        self.start_engine()
        self.ducker.recover()  # volumes a crash left turned down
        threading.Thread(target=self.warm, name="pos-warm", daemon=True).start()
        self.sync_wake()
        self.sync_island()
        threading.Thread(target=self.watch_stop, name="pos-stop", daemon=True).start()
        self.write_status("ready")
        _log.info("voice ready", extra={"fields": {"hotkey": self.hotkey_error is None}})
        last_reload = time.monotonic()
        while not self.stop.is_set():
            try:
                trigger = self.triggers.get(timeout=1.0)
            except queue.Empty:
                self.speak_queued()
                self.watch_rest()
                if time.monotonic() - self.primed_at > PRIME_EVERY_S:
                    # Other model work (summaries, the video sorter, recall) replaces what
                    # Ollama has read: read the agent's prompt again while nothing's asked.
                    self.primed_at = time.monotonic()
                    self.prime_agent()
                if time.monotonic() - last_reload > 10:
                    last_reload = time.monotonic()
                    self.cfg = load_config()
                    if not self.cfg.voice.enabled or runtime.stop_requested(self.cfg.runtime_dir):
                        break
                    if self.engine is not None and self.engine.output_changed():
                        self.restart_audio()  # TV to headphones: cancel the new device
                    self.sync_wake()
                    self.sync_island()
                    self.stt.unload_if_idle()
                    self.stt_fast.unload_if_idle()
                    self.write_status("ready")
                continue
            while not self.triggers.empty():  # presses made while busy count once
                trigger = "typed" if self.triggers.get_nowait() == "typed" else trigger
            if not self.typed.empty():
                trigger = "typed"  # a typed prompt is never lost behind a press
            self.converse(trigger)
            if self.wake_dirty or self.resting():  # a rest ended or began this turn
                self.wake_dirty = False
                self.sync_wake()
        self.shutdown()

    def restart_audio(self) -> None:
        """The default output changed: start the engine (and the wake word on it) again."""
        _log.info("output device changed: restarting the audio engine")
        self.shutdown()
        self.start_engine()
        self.sync_wake()

    def shutdown(self) -> None:
        if self.wake is not None:
            with contextlib.suppress(Exception):
                self.wake.close()
            self.wake = None
        if self.engine is not None:
            with contextlib.suppress(Exception):
                self.engine.stop()
            self.engine = None

    def speak_queued(self) -> None:
        """Say what the daemon queued (a reminder, a briefing), while nothing else is going on."""
        queued = take_speech(self.cfg.runtime_dir)
        if not modes.effects(self.cfg.runtime_dir).speak_announcements:
            return  # gaming: announcements are dropped, not said over the game later
        for text in queued:
            self.interrupt.clear()  # a stopped turn earlier mustn't silence a reminder now
            self.stopped_by_you = False
            self.turn_trigger = "queued"
            self.write_status("speaking")
            self.say(text)
            self.write_status("ready")

    def converse(self, trigger: str) -> None:
        """One turn, then any follow-ups: a request it was told to make next ("no, at 5 pm
        instead"), and whatever you say in the few seconds after a reply, without the hotkey.
        "Thanks" or silence ends it; so does a press (that starts a fresh turn). Other apps'
        sound is turned down for all of it."""
        self.ducker.level = self.cfg.voice.duck  # the config is re-read every 10 s
        with self.ducker.turn():
            self._converse(trigger)

    def _converse(self, trigger: str) -> None:
        typed = trigger == "typed"
        if typed:
            try:
                more = self.respond("typed", text=self.typed.get_nowait())
            except queue.Empty:
                return
        else:
            more = self.respond(trigger)
        for _ in range(MAX_FOLLOWUPS):
            if self.stop.is_set() or not self.triggers.empty():
                return
            if self.next_request:
                text, self.next_request = self.next_request, None
                more = self.respond("followup", text=text)
                continue
            followups = modes.effects(self.cfg.runtime_dir).followup
            if typed or not more or self.cfg.voice.followup_s <= 0 or not followups:
                return  # typed: the next prompt is typed too, so the mic isn't opened
            if self.resting():
                return  # "take 10": no listening after her reply either
            more = self.respond("followup")

    def launch_popup(self) -> None:
        """Show the voice popup for this turn, off-thread: recording never waits on it, and a
        popup that fails to start never affects voice (the error is kept for `doctor`)."""
        if not self.cfg.voice.popup or not modes.effects(self.cfg.runtime_dir).popup:
            return
        threading.Thread(
            target=_launch_popup, args=(self.cfg,), name="pos-popup", daemon=True
        ).start()

    def warm(self) -> None:
        """Load speech in and out and build the index now, so the first command is fast."""
        steps: list[Callable[[], object]] = [
            self.index.refresh, self.stt_fast.warm, self.speaker.warm, self.stt.warm
        ]  # fmt: skip
        if self.cfg.voice.beats:
            steps.insert(3, self.beats.prepare)  # made once per voice, then just loaded
        for step in steps:
            try:
                step()
            except Exception as exc:
                _log.warning(
                    "warm-up step failed", extra={"fields": {"exc_type": type(exc).__name__}}
                )
        self.prime_agent()  # the agent's prompt read now, not on your first request

    def prime_agent(self) -> None:
        """Have the model read the agent's prompt now, on a thread of its own, so the next
        request reuses it (about 0.3 s instead of about 30 s on this GPU). Only while the
        model is kept on the GPU anyway (llm.keep_on_gpu) and not in gaming mode, so it never
        loads the model you didn't ask for. One at a time; it never holds up a turn."""
        cfg = self.cfg
        if not (cfg.llm.enabled and cfg.agent.enabled and cfg.llm.keep_on_gpu):
            return
        if modes.effects(cfg.runtime_dir).unload_model:
            return
        if not self._priming.acquire(blocking=False):
            return

        stop = threading.Event()  # set when a turn starts: it never waits behind this
        self._prime_stop = stop

        def go() -> None:
            from personal_os.actions import agent
            from personal_os.llm.provider import LLMCancelled
            from personal_os.storage.db import open_db

            try:
                provider = self.provider()
                prime = getattr(provider, "prime", None)
                if prime is None:
                    return
                conn = open_db(cfg.db_path)
                try:
                    system = agent.agent_prompt(self.executor(conn, provider))
                finally:
                    conn.close()
                took = prime(system, cancel=stop)
                self.primed_at = time.monotonic()
                _log.info("agent prompt primed", extra={"fields": {"s": round(took, 1)}})
            except LLMCancelled:
                _log.info("priming gave way to a turn")
            except Exception as exc:
                _log.warning("priming failed", extra={"fields": {"exc_type": type(exc).__name__}})
            finally:
                self._priming.release()

        threading.Thread(target=go, name="pos-prime", daemon=True).start()

    def warm_stt(self) -> None:
        self.stt_fast.warm()
        self.stt.warm()

    def respond(self, trigger: str, text: str | None = None) -> bool:
        """One exchange. `text`: a request to handle without listening. Returns True when a
        reply was spoken in full, so a follow-up can be listened for."""
        entry: dict[str, Any] = {"at": self.clock.now().isoformat(), "trigger": trigger}
        t0 = time.monotonic()
        if self._prime_stop is not None:
            self._prime_stop.set()  # a prompt read ahead gives way: Ollama does one at a time
        self.interrupt.clear()
        self.stopped_by_you = False
        self.unanswered = False
        self.turn_trigger = trigger
        preroll, self.barge_frames = self.barge_frames, []
        # If speech recognition was unloaded while idle, load it while you're still talking.
        threading.Thread(target=self.warm_stt, name="pos-stt-warm", daemon=True).start()
        self.turn = {
            "id": f"{time.time_ns():x}", "trigger": trigger, "state": "listening",
            "started_at": entry["at"], "heard": "", "reply": "", "question": "",
        }  # fmt: skip
        self.write_status("listening", trigger=trigger)
        self.launch_popup()
        spoke = False
        self._ended = False  # the conversation ended with this turn ("thanks, that's all")
        given = text is not None
        try:
            if not given:
                text = self._hear(trigger, preroll, entry)
                if text is None:
                    return False
            assert text is not None
            entry["heard"] = text
            if not given and self.name_fixes:
                entry["names_fixed"] = [f"{a} -> {b}" for a, b in self.name_fixes]
            entry["listen_s"] = round(time.monotonic() - t0, 1)
            if self.last_listen:
                entry["audio"] = dict(self.last_listen)
            if self._not_a_request(text, given, trigger, entry):
                return False
            self._start_thinking(text, t0)
            t1 = time.monotonic()
            reply = self._reply(text, given, trigger, entry)
            if reply is None:
                return False
            entry["reply"] = reply
            entry["handle_s"] = round(time.monotonic() - t1, 1)
            if self.interrupt.is_set():
                return False
            spoke = self._speak_reply(reply, entry)
        except Exception as exc:  # never let one request kill the voice process
            if not self.interrupt.is_set():  # a stopped model call isn't a failure
                entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
                _log.warning(
                    "voice request failed", extra={"fields": {"exc_type": type(exc).__name__}}
                )
                self.say("Sorry, something went wrong.")
        finally:
            self._close_turn(entry, t0)
        return spoke

    def _hear(self, trigger: str, preroll: list[Any], entry: dict[str, Any]) -> str | None:
        """Listen for the request, as the trigger calls for. None: nothing is to be done (a
        muted mic, her own voice, a wake word with no "Donna" in it)."""
        if trigger == "hotkey" and mic_muted():
            # A muted mic records silence: say so, rather than "nothing heard".
            entry["route"] = "mic muted"
            entry["reply"] = MIC_MUTED
            self.turn_update(reply=MIC_MUTED, state="speaking")
            self.say(MIC_MUTED)
            return None
        if trigger == "followup":
            self.speaker.earcon("more")  # softer: "anything else?"
            return self.listen(start_timeout_s=self.cfg.voice.followup_s)
        if trigger != "barge":  # when you interrupted, you're already talking
            self.speaker.earcon("listen")  # the canceller keeps it out of the mic
        carry = trigger in ("barge", "wake") and bool(preroll)
        text = self.listen(preroll, wake=trigger == "wake") if carry else self.listen()
        if trigger == "barge" and text and own_words(text, self.said_last):
            # Her own voice, leaking past the echo canceller ("Did you mean?" while she
            # asked "Did you mean vscode?"): not you, so nothing is done.
            entry["heard"] = text
            entry["route"] = "her own voice (ignored)"
            return None
        if trigger != "wake" or not text:
            return text
        if (
            carry
            and not mentions_wake(text, list(self.cfg.voice.wake_words))
            and not self.clearly_a_request(text)
        ):
            # The wake word fired, but there's no "Donna" in what was recorded: it was
            # something else (a video, people talking), so it isn't acted on.
            entry["heard"] = text
            entry["route"] = "no wake word in it"
            return None
        if not _without_wake(text):
            self.speaker.earcon("listen")  # still only "Donna": ask with the tone
            return self.listen()
        return _without_wake(text)  # what came before "Donna" isn't the request

    def _not_a_request(self, text: str, given: bool, trigger: str, entry: dict[str, Any]) -> bool:
        """True when what was heard ends the turn here: nothing, "stop", a goodbye after a
        reply, or half a sentence."""
        from personal_os.context.route import incomplete

        if not text:
            entry["route"] = "nothing heard"
            if trigger == "followup":
                entry["quiet"] = True  # the window closed unused: not worth a log line
            return True
        if not given and _STOP_WORDS.match(_without_wake(text) or text):
            # "Stop" as the request: end it all here. Not "pause the music" (that's "pause"),
            # and nothing is said back; the popup closes.
            entry["route"] = "stopped by you"
            self.cancel_turn()
            return True
        if trigger == "followup" and not given and dialogue.closing(text):
            entry["route"] = "end of conversation"
            self.convo.clear()
            self._ended = True
            return True
        # Cut off by a pause ("Can you open the-"). Typed text can't be: "play" typed in the
        # island is a whole request (17 Nov: it got no answer at all).
        if trigger != "typed" and incomplete(text):
            entry["route"] = "incomplete"
            self.say(f"Sorry, I only caught: {text.rstrip('-. ')}. Please say it again.")
            return True
        return False

    def _start_thinking(self, text: str, t0: float) -> None:
        assert self.turn is not None
        self.turn["heard"] = text
        self.turn["state"] = "thinking"
        self.write_status("thinking", heard=text)
        self.asked = {}
        self.announced = ""
        self.streamed, self.first_said_s = "", None
        self.beat_said = ""
        self.turn_t0 = t0
        self.last_trace = []

    def _reply(self, text: str, given: bool, trigger: str, entry: dict[str, Any]) -> str | None:
        """The reply: by rules when they know it, else the model's. None: one stray word while
        talking over a reply or after one, which isn't answered."""
        from personal_os.context.route import route

        # A typed prompt gets the quick commands too ("open brave"), as speech does.
        reply = None if given and trigger != "typed" else self.fast(text)
        if self.asked:
            entry["asked"] = self.asked
        if reply is not None:
            entry["route"] = "fast"
        elif not given and trigger in ("barge", "followup") and _fragment(text):
            # One stray word while talking over a reply or after one ("Not."): not a request,
            # so it isn't sent to the model to be answered.
            entry["route"] = "ignored (one word)"
            return None
        elif not given and _fragment(text):
            # One word that isn't a command ("code."): most of it was missed. Ask again rather
            # than have the model guess, with the old conversation, for 40 s.
            entry["route"] = "asked again (one word)"
            reply = f"Sorry, I only caught “{text.strip(' .,!?')}”. Please say it again."
        else:
            # Not a quick command: questions and requests get the accurate transcript.
            if not given:
                text = self.accurate_text() or text
            entry["heard"] = text
            self.turn_update(heard=text)
            entry["route"] = route(text)
            reply = self.handle(text)
        if self.unanswered and reply and "declined" in reply:
            reply = "I didn't hear a yes or no, so I didn't do it."
        return reply

    def _speak_reply(self, reply: str, entry: dict[str, Any]) -> bool:
        """Say what's left of the reply; True when it was said in full."""
        if self.streamed:
            entry["first_words_s"] = self.first_said_s
        if self.beat_said:
            entry["beat"] = self.beat_said
        if reply and reply == self.announced:
            return True  # already said before the action ran
        if not reply:
            return False
        assert self.turn is not None
        self.turn.update(reply=reply, state="speaking", progress="")
        self.write_status("speaking")
        rest = unsaid(spoken(reply), self.streamed)
        t2 = time.monotonic()
        if rest:
            self.wait_for_popup(reply)
            self.say(rest)
        entry["speak_s"] = round(time.monotonic() - t2, 1)
        return not self.interrupt.is_set()

    def _close_turn(self, entry: dict[str, Any], t0: float) -> None:
        """Whatever happened: the history, the popup's last state, the conversation, the log."""
        entry["total_s"] = round(time.monotonic() - t0, 1)
        stopped = self.interrupt.is_set() and "error" not in entry
        if stopped:
            cut = "stopped" if self.stopped_by_you else "interrupted"
            if not str(entry.get("route", "")).startswith("stopped"):
                entry["route"] = f"{entry.get('route') or 'listening'} ({cut})"
        if self.turn is not None:
            if self.stopped_by_you:
                self.turn["dismissed"] = True  # the popup closes now
            said = entry.get("reply") or self.turn["reply"]
            self.turn.update(
                state="done", done_at=self.clock.now().isoformat(), progress="",
                question="", heard=entry.get("heard") or self.turn["heard"],
                reply="Stopped." if stopped and self.stopped_by_you else said,
                **({"error": "Something went wrong."} if "error" in entry else {}),
            )  # fmt: skip
        if self.last_trace:
            entry["trace"] = self.last_trace
        if not entry.get("quiet"):
            record_history(self.cfg.runtime_dir, entry)
        if self.triggers.empty():  # (one waiting is the next turn's: it reads that tap)
            self.close_bridge()  # a wake word's tap the recording didn't use
        # A stopped exchange isn't something to build on later.
        ended = self._ended or self.stopped_by_you
        if entry.get("heard") and "error" not in entry and not ended:
            self.convo.add(entry["heard"], entry.get("reply", ""), str(entry.get("route", "")))
        _log.info(
            "voice request",
            extra={
                "fields": {
                    "route": entry.get("route"),
                    "total_s": entry["total_s"],
                    "failed": "error" in entry,
                }
            },
        )
        self.write_status("ready")


# "Donna" as Whisper writes it. Seen on 13 Nov: the wake word engine heard "donna" every time,
# and Whisper wrote "Don't know", "Done now", "Done up", so every wake was thrown away as "no
# wake word in it". Multi-word sound-alikes count anywhere near the start; a bare "done" only
# as the very first word (that's where the wake word is).
_DONNA = (
    r"(?:donna|dona|donnah|donah|dawna|danna|donner|doner|donor|"
    r"don'?t\s+know|dunno|done\s+(?:now|up|a)|don\s+a)"
)
_WAKE_ONLY = re.compile(
    rf"^\W*(?:(?:hey|hi|hello|ok|okay|oh)\W+)?(?:{_DONNA}|done|dana|i'?m\s+done)\b\W*", re.I
)  # "I'm done": "Hi Donna" run together (seen 13 Nov), only as the very first words
# The wake word within the first few words: "so yeah, hey Donna, open Brave".
_WAKE_NEAR_START = re.compile(
    rf"^(?:\W*[\w']+){{0,6}}?\W*(?:(?:hey|hi|hello|ok|okay|oh)\W+)?{_DONNA}\b\W*",
    re.I,
)
# Said as the whole request: stop everything and close (media has "pause the music").
_STOP_WORDS = re.compile(
    r"^\W*(?:ok(?:ay)?\W+)?(?:stop(?:\s+(?:it|that|now|talking|speaking|listening))?|"
    r"cancel(?:\s+(?:it|that))?|never\s*mind|nevermind|enough|be\s+quiet|shut\s+up|"
    r"quiet|forget\s+it|that'?s\s+(?:all|it|enough))(?:\s+please)?\W*$",
    re.I,
)
VOICE_MAX_STEPS = 3  # model calls per spoken request (each 5-15 s on this laptop)
PRIME_EVERY_S = 300  # read the agent's prompt ahead this often while idle (cheap if still read)
TYPED_ANSWER_S = 60.0  # how long a typed turn's question waits for a typed answer
# Lookups slow enough to be worth a beat first: a model call (recall), the database, or a
# round trip to the browser or Google.
SLOW_TOOLS = frozenset(
    {"recall", "search_context", "browser_read", "whats_playing", "calendar_today",
     "mail_unread", "project_items"}
)  # fmt: skip
ACTIVE = ("listening", "thinking", "speaking")


def own_words(heard: str, said: str) -> bool:
    """Is what was heard just (part of) what she was saying? Then it was her own voice."""
    from rapidfuzz import fuzz

    h = re.sub(r"[^a-z0-9 ]", "", heard.lower()).strip()
    s = re.sub(r"[^a-z0-9 ]", "", said.lower()).strip()
    if len(h) < 4 or not s:
        return False
    return fuzz.partial_ratio(h, s) >= 85


def mentions_wake(text: str, words: list[str]) -> bool:
    """Is the wake word (or what speech recognition makes of it: "Dana", "Donner") in it?"""
    from rapidfuzz import fuzz

    wanted = [w.strip().lower() for w in words if w.strip()] or ["donna"]
    if "donna" in wanted and (_WAKE_ONLY.match(text) or _WAKE_NEAR_START.match(text)):
        return True  # "Don't know, open Brave": Whisper's spelling of it, where it's said
    for token in re.findall(r"[a-z']+", text.lower()):
        if len(token) >= 4 and any(fuzz.ratio(token, w) >= 65 for w in wanted):
            return True
    return False


def confirm_question(pending: dict[str, Any]) -> str:
    """What to ask before an action, in plain words: "Open VS Code?", "Close Brave?"."""
    tool = str(pending.get("tool", ""))
    args = pending.get("args") or {}

    def short(path: Any) -> str:
        p = str(path).rstrip("/\\")
        return re.split(r"[/\\]", p)[-1] or p

    if tool == "open_app":
        q = f"Open {args.get('app')}"
        if args.get("target"):
            q += f" with {short(args['target'])}"
    elif tool == "close_app":
        q = f"Close {args.get('app')}"
    elif tool in ("open_path", "reveal_path"):
        q = f"{'Open' if tool == 'open_path' else 'Show'} {short(args.get('path', ''))}"
    elif tool == "open_url":
        from urllib.parse import urlsplit

        q = f"Open {urlsplit(str(args.get('url', ''))).hostname or 'that page'}"
    else:
        preview = str(pending.get("preview", ""))
        line = next((ln.strip() for ln in preview.splitlines() if ln.strip()), "")
        plain = bool(line) and len(line) <= 90 and not re.search(r"[\\/{}\[\]=]|\.exe\b", line)
        q = line if plain else tool.replace("_", " ")
        q = q[:1].upper() + q[1:]
    return q.rstrip(" .?") + "?"


def question_from_prompt(prompt: str) -> str:
    """The question from an executor prompt alone (no details of the action to hand)."""
    lines = prompt.splitlines()
    first = lines[0].split(" (tier")[0].replace("_", " ") if lines else "do that"
    detail = next(
        (
            ln.strip()
            for ln in lines[1:]
            if ln.strip() and not ln.startswith("Proceed") and not ln.strip().startswith("!")
        ),
        "",
    )
    return f"Shall I {first}: {detail[:160]}?" if detail else f"Shall I {first}?"


def _fragment(text: str) -> bool:
    """A single word that isn't something on its own ("Not.", "Big."), unlike "stop",
    "thanks" or "yes", which the router or the conversation handle."""
    words = re.findall(r"[a-z']+", text.lower())
    return len(words) <= 1 and (not words or words[0] not in _ONE_WORD_REQUESTS)


_ONE_WORDS = """stop cancel thanks thank yes no okay ok mute unmute louder quieter screenshot
lock pause play next previous hello hi bye goodbye help"""
_ONE_WORD_REQUESTS = frozenset(_ONE_WORDS.split())


def _without_wake(text: str) -> str:
    """What was said besides the wake word: "Hey Donna, open Brave" -> "open Brave", and
    "so yeah. Donna, open Brave" -> "open Brave" (what came before isn't the request)."""
    cut = _WAKE_ONLY.sub("", text, count=1)
    if cut == text:
        cut = _WAKE_NEAR_START.sub("", text, count=1)
    return cut.strip(" ,.!?")


def _launch_popup(cfg: Config) -> None:
    try:
        from personal_os.interfaces import island, popup

        if island.wanted(cfg):
            island.launch(cfg)  # the island is already up; this starts it if it died
        else:
            popup.launch(cfg)
    except Exception as exc:
        _log.warning("voice popup not opened", extra={"error": type(exc).__name__})
        with contextlib.suppress(Exception):  # even the import may be what failed
            popup.record_error(cfg.runtime_dir, f"{type(exc).__name__}: {exc}")


SPOKEN_SENTENCES = 2
MAX_FOLLOWUPS = 8  # a conversation ends after this many follow-ups without a press


_JOIN = re.compile(
    r"\s*(?:,\s*)?\b(?:and\s+then|and\s+also|and|then|also|plus)\b\s*|\s*[,;]\s*", re.I
)


def split_requests(text: str) -> list[str]:
    """ "Pause the music and take 10" -> ["Pause the music", "take 10"]; one part when there's
    no "and", "then" or comma. The wake word in front isn't a part."""
    from personal_os.context.route import strip_wake

    body = strip_wake(text).strip().rstrip(".!?")
    return [p.strip(" .,!?") for p in _JOIN.split(body) if p and p.strip(" .,!?")]


def handled_by_rules(part: str, index: Any, threshold: float) -> bool:
    """Would the rules alone do this part, start to finish (no model, no question back)?"""
    from personal_os.actions import music, reminder_parse
    from personal_os.voice import rest, router

    if rest.parse(part) is not None:
        return True
    r = reminder_parse.parse(part)
    if r is not None:
        return not r.missing
    if music.song_request(part) is not None:
        return True
    intent = router.route(part, index, threshold=threshold)
    return intent is not None and intent.sure and bool(intent.calls)


class SentenceSpeaker:
    """Says the agent's sentences as they're written (docs/AGENT.md, phase 11), on its own
    thread, in order, at most SPOKEN_SENTENCES of them (the rest is on screen). Each one is
    shown in the popup before it's said. Nothing is said once the turn is interrupted, or
    when an action was already announced (its reply would repeat the announcement)."""

    def __init__(self, voice: Voice) -> None:
        self.voice = voice
        self.queue: queue.Queue[str | None] = queue.Queue()
        self.taken: list[str] = []  # handed to the thread
        self.spoken: list[str] = []  # said in full
        self.thread: threading.Thread | None = None
        self.first_s: float | None = None

    def add(self, sentence: str) -> None:
        v = self.voice
        if v.announced or v.interrupt.is_set() or len(self.taken) >= SPOKEN_SENTENCES:
            return
        self.taken.append(sentence)
        self.queue.put(sentence)
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="pos-say-early", daemon=True)
            self.thread.start()

    def _run(self) -> None:
        v = self.voice
        while (sentence := self.queue.get()) is not None:
            if v.interrupt.is_set():
                continue  # drained, never said
            shown = " ".join([*self.spoken, sentence])
            v.show("speaking", reply=shown, progress="")
            v.wait_for_popup(shown)
            if self.first_s is None:
                self.first_s = round(time.monotonic() - v.turn_t0, 1)
            v.say(sentence)
            if not v.interrupt.is_set():
                self.spoken.append(sentence)

    def close(self) -> None:
        """Wait until what's queued is said (or the turn is stopped)."""
        if self.thread is not None:
            self.queue.put(None)
            self.thread.join()

    @property
    def said(self) -> str:
        return " ".join(self.spoken)


def unsaid(text: str, said: str) -> str:
    """What's left to say of `text` once `said` (its start) has been said. If what was said
    isn't its start (the reply was corrected after a sentence went out), all of it."""
    whole, done = " ".join(text.split()), " ".join(said.split())
    if not done:
        return whole
    return whole[len(done) :].strip() if whole.startswith(done) else whole


def spoken(reply: str) -> str:
    """What's said out loud: the first two sentences (or a list's heading and first items).
    The whole answer is in the popup, which says so."""
    lines = [ln.strip() for ln in reply.splitlines() if ln.strip()]
    if len(lines) > 1:  # a list: heading plus the first three items
        items = [ln.lstrip("- ").strip() for ln in lines[1:4]]
        more = " The rest is on screen." if len(lines) > 4 else ""
        return lines[0] + " " + "; ".join(items) + "." + more
    parts = re.split(r"(?<=[.!?])\s+", reply.strip())
    if len(parts) <= SPOKEN_SENTENCES:
        return reply
    return " ".join(parts[:SPOKEN_SENTENCES]) + " The rest is on screen."


HISTORY = "voice_history.jsonl"
HISTORY_KEEP = 500  # about a week of use: enough for `voice misses` (evals/misses.py)


def record_history(runtime_dir: Path, entry: dict[str, Any]) -> None:
    """The last few exchanges, on this laptop only (runtime folder), for `voice log` and the
    dashboard. Older lines are dropped."""
    path = runtime_dir / HISTORY
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text("utf-8").splitlines() if path.exists() else []
    lines = [*lines, json.dumps(entry, ensure_ascii=False)][-HISTORY_KEEP:]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


SAY_DIR = "say"
_said = 0
STOP_FILE = "voice_stop.json"


def request_stop(runtime_dir: Path) -> None:
    """Ask the running voice process to stop what it's doing now (the popup's Stop / Esc)."""
    runtime_dir.mkdir(parents=True, exist_ok=True)
    runtime.write_json_atomic(runtime_dir / STOP_FILE, {"at": time.time()})


def take_stop(runtime_dir: Path, max_age_s: float = 3.0) -> bool:
    """A fresh stop request, removed once read (an old one never stops a later turn)."""
    path = runtime_dir / STOP_FILE
    if not path.exists():
        return False
    data = runtime.read_json(path) or {}
    path.unlink(missing_ok=True)
    try:
        return time.time() - float(data.get("at", 0)) <= max_age_s
    except (TypeError, ValueError):
        return False


ASK_FILE = "voice_ask.json"


def request_ask(runtime_dir: Path, *, text: str = "", talk: bool = False) -> None:
    """From the popup: a prompt you typed, or Talk (start listening, as the hotkey does)."""
    runtime_dir.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"at": time.time()}
    if text:
        data["text"] = text
    if talk:
        data["talk"] = True
    runtime.write_json_atomic(runtime_dir / ASK_FILE, data)


def take_ask(runtime_dir: Path, max_age_s: float = 10.0) -> dict[str, Any] | None:
    """A fresh prompt or Talk press from the popup, removed once read. An old one (voice was
    restarting) is dropped rather than acted on late."""
    path = runtime_dir / ASK_FILE
    if not path.exists():
        return None
    data = runtime.read_json(path) or {}
    path.unlink(missing_ok=True)
    try:
        fresh = time.time() - float(data.get("at", 0)) <= max_age_s
    except (TypeError, ValueError):
        return None
    if not fresh:
        return None
    text = " ".join(str(data.get("text") or "").split())
    if text:
        return {"text": text}
    return {"talk": True} if data.get("talk") else None


def queue_speech(runtime_dir: Path, text: str) -> bool:
    """Ask the running voice process to say `text` when it's free (False if voice isn't
    running: then the caller speaks it). Spoken between conversations, never over one."""
    if not text.strip() or not status(runtime_dir).get("running"):
        return False
    d = runtime_dir / SAY_DIR
    d.mkdir(parents=True, exist_ok=True)
    # Time first (they're said in order), then a counter: Windows' clock is coarse, and two
    # reminders due together must not share a name and overwrite each other.
    global _said
    _said += 1
    name = f"{time.time_ns():020d}-{os.getpid()}-{_said:06d}.json"
    runtime.write_json_atomic(d / name, {"text": text[:2000]})
    return True


def take_speech(runtime_dir: Path, max_age_s: float = 600) -> list[str]:
    """Queued announcements, oldest first; each file is removed once read. Old ones (voice
    was busy or stopped for ten minutes) are dropped rather than spoken late."""
    d = runtime_dir / SAY_DIR
    if not d.is_dir():
        return []
    out = []
    now_ns = time.time_ns()
    for f in sorted(d.glob("*.json")):
        data = runtime.read_json(f)
        f.unlink(missing_ok=True)
        try:
            age_s = (now_ns - int(f.stem.split("-")[0])) / 1e9
        except ValueError:
            continue
        if data and isinstance(data.get("text"), str) and age_s <= max_age_s:
            out.append(data["text"])
    return out


def local_time(iso: str, fmt: str = "%H:%M:%S") -> str:
    """A stored UTC timestamp as your local clock time, for display."""
    from datetime import datetime

    try:
        return datetime.fromisoformat(iso).astimezone().strftime(fmt)
    except (TypeError, ValueError):
        return ""


def history(runtime_dir: Path, last: int = 10) -> list[dict[str, Any]]:
    path = runtime_dir / HISTORY
    if not path.exists():
        return []
    out = []
    for line in path.read_text("utf-8").splitlines()[-last:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def status(runtime_dir: Path) -> dict[str, Any]:
    """The voice process's status, checked against the real process (a killed process leaves
    its last status behind)."""
    import psutil

    path = runtime_dir / STATUS
    try:
        data: dict[str, Any] = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {"state": "not running", "running": False}
    pid = int(data.get("pid") or 0)
    alive = False
    if pid and psutil.pid_exists(pid):
        try:
            cmd = " ".join(psutil.Process(pid).cmdline())
            alive = "personal_os.voice" in cmd
        except psutil.Error:
            alive = False
    if not alive:
        data["state"] = "not running"
    data["running"] = alive
    return data


def google_client(cfg: Config) -> Any:
    from personal_os.integrations import google

    return google.Google(cfg.data_dir) if google.connected(cfg.data_dir) else None


def main() -> int:
    cfg = load_config()
    setup_logging(cfg.logs_dir)
    lock = runtime.InstanceLock(cfg.runtime_dir / LOCK)
    try:
        lock.acquire()
    except runtime.AlreadyRunningError:
        return 0
    try:
        Voice(cfg).run()
    finally:
        lock.release()
        Path(cfg.runtime_dir / STATUS).unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
