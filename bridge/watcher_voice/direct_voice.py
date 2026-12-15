"""Direct Watcher <-> Hermes on the home LAN. Never log speech, OTA paths or credentials."""

from __future__ import annotations
import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import secrets
import signal
import sys
import time
import uuid
from aiohttp import web, WSMsgType
from voice_audio import Decoder, EnergyVad, encode_frames, OpusStream
from voice_stream import Segments, exchange, spoken
from voice_long import LongSpeech, MAX_SECONDS, RATE, START as LONG_START, subtitle
from voice_turns import (
    BYTES_PER_MS,
    CANDIDATE,
    PREROLL,
    OpenDraft,
    wait_seconds,
    clarification,
    pause_settings,
    turn_pause,
)
from voice_sight import RecentFrame, prepare
from voice_stop import end_conversation
from voice_delivery import ImportSlot
from collections import deque
from voice_camera import CameraServer
from voice_mobile import LOOPBACK, VOICE_PATH, attach_origin, home_ssid, load_mobile, mobile_app
from voice_display import Screen, expression, intent as display_intent
from voice_knowledge import SOURCES, PRIVATE
from voice_speech import synthesize, transcribe, speaker_chunk
from warm_silero import WarmSilero, selected_voice, _PRESETS

from watcher_config import STATE, WORKSPACE

ROOT = Path(__file__).resolve().parent

LOG = logging.getLogger("watcher.direct")
MAX_SPEECH = MAX_SECONDS * RATE
OPEN_GRACE = 0.85
NO_ACTION_LIMIT = 11.0  # Startup without a verified worker.
READY_REPLY_LIMIT = 30.0  # Total from the request until the first answer or tool.
WAIT_HINT = 6.0
FOLLOW_LIMIT = 3
FOLLOW_TTL = 90
FRAME_SECONDS = 0.060
SEND_AHEAD = 2 * FRAME_SECONDS
DRAIN_MARGIN = 0.21
SCREEN_VERSIONS = ("1.8.6", "1.8.7")


class RenderFailure(Exception):
    """A local synthesis failure never authorizes retrying the agent's work."""


def save_private(path, data):
    tmp = path.with_name("." + uuid.uuid4().hex)
    with tmp.open("x") as f:
        os.chmod(tmp, 0o600)
        json.dump(data, f)
    os.replace(tmp, path)


class ProfileAgent:
    def __init__(self, state):
        self.state = state
        self.lock = asyncio.Lock()
        self.recent_verified = None

    @contextlib.asynccontextmanager
    async def preload(self, *, poll=False):
        # Only one voice connection. Import Hermes while Whisper is transcribing.
        proc = None
        script = (
            ROOT / "voice_agent.py"
            if self.state == STATE and not poll
            else ROOT.parent / "hermes_adapter.py"
        )
        # A private, single-request worker verifies the host's view decision
        # without installing or reloading the camera model in the Hermes profile.
        view_key = secrets.token_bytes(32) if self.state == STATE and not poll else None
        launch = asyncio.create_task(
            asyncio.create_subprocess_exec(
                os.environ.get("WATCHER_HERMES_PYTHON") or sys.executable,
                "-B",
                str(script),
                "--poll-voice" if poll else "--voice-preload",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
                limit=1024 * 1024,
                cwd=WORKSPACE,
                env={
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith("HERMES_")
                    and k not in ("PYTHONPATH", "PYTHONHOME", "WATCHER_VIEW_KEY")
                }
                | ({"WATCHER_VIEW_KEY": view_key.hex()} if view_key else {}),
            )
        )
        try:
            proc = await asyncio.shield(launch)
            proc.watcher_view_key = view_key
            yield proc
        finally:
            if proc is None:
                with contextlib.suppress(OSError):
                    proc = await launch
            cleanup = getattr(proc, "voice_cleanup", None)
            if cleanup is not None:
                await asyncio.gather(cleanup, return_exceptions=True)
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    await proc.wait()

    async def ask(
        self,
        question,
        proc=None,
        *,
        emit=None,
        photo=None,
        phase=None,
        firmware=None,
        preview=None,
        long_voice=False,
    ):
        if proc is None:
            async with self.preload() as fresh:
                return await self.ask(
                    question,
                    fresh,
                    emit=emit,
                    photo=photo,
                    phase=phase,
                    firmware=firmware,
                    preview=preview,
                    long_voice=long_voice,
                )
        async with self.lock:
            file = self.state / "dialog.json"
            if not file.exists():
                sid = "watcher-agent-" + uuid.uuid4().hex
                save_private(file, dict(session_id=sid, root_session_id=sid))
            data = json.loads(file.read_text())
            if not re.fullmatch(r"watcher-agent-[a-f0-9]{32}", data["root_session_id"]):
                raise RuntimeError("session scope")
            payload = dict(data, kind="direct_voice", text=question, voice_live=self.state == STATE)
            if self.state == STATE:
                payload["profile_turn"] = secrets.token_hex(16)
                if long_voice and photo is None:
                    payload["long_voice"] = True
                if firmware:
                    payload["watcher_firmware"] = firmware
            limit = 80 if photo or self.state != STATE else 1830
            if (
                self.recent_verified
                and time.monotonic() < self.recent_verified[0]
                and photo is None
            ):
                payload["previous_verified"] = self.recent_verified[1]
            if photo is not None:
                payload["watcher_photo"] = photo
            if emit is not None:
                chunks = Segments(emit)
                result = await asyncio.wait_for(
                    exchange(proc, payload, chunks, phase=phase, preview=preview), limit
                )
            else:
                response, _ = await asyncio.wait_for(
                    proc.communicate(json.dumps(payload).encode()), limit
                )
                result = json.loads(response)
            checked = (
                result.get("zero_tools") is True and result.get("tool_scope", "none") == "none"
            )
            if (
                result.get("zero_tools") is False
                and result.get("tool_scope") == "watcher_read"
                and result.get("voice_route")
                in ("memory", "owner", "board", "project", "projects", "team", "chat", "web")
            ):
                reads = result.get("reads")
                checked = (
                    isinstance(reads, list)
                    and len(reads) <= 4
                    and all(n in SOURCES or (self.state == STATE and n in PRIVATE) for n in reads)
                )
                if checked and reads:
                    LOG.info("agent read=%s", ",".join(reads))
            if (
                self.state == STATE
                and photo is None
                and result.get("zero_tools") is False
                and result.get("tool_scope") == "profile_agent"
                and result.get("voice_route")
                in ("native", "private", "owner", "consult", "clarify", "unconfirmed", "handoff")
            ):
                checked = result.get("profile_turn") == payload["profile_turn"]
            if (
                (
                    proc.returncode
                    and not isinstance(getattr(proc, "voice_cleanup", None), asyncio.Task)
                )
                or not checked
                or result.get("root_session_id") != data["root_session_id"]
                or not result.get("answer")
            ):
                raise RuntimeError("no verified answer")
            if result.get("voice_route") in (
                "native",
                "chat",
                "team",
                "board",
                "handoff",
                "private",
                "restricted",
                "clarify",
                "unconfirmed",
                "web",
                "projects",
                "project",
                "memory",
                "photo",
                "consult",
                "owner",
            ):
                LOG.info("agent source=%s", result["voice_route"])
            if result["session_id"] != data["session_id"]:
                data["session_id"] = result["session_id"]
                save_private(file, data)
            self.recent_verified = None
            if result.get("remember_short") is True and result.get("voice_route") in (
                "owner",
                "consult",
                "clarify",
            ):
                self.recent_verified = time.monotonic() + 100, result["answer"][:800]
            if emit is not None:
                chunks.finish(result["answer"])
            return spoken(result["answer"])

    async def poll(self):
        """A cheap file check precedes any access to Hermes. Never poll unrelated tasks."""
        from voice_consult import pending

        file = self.state / "dialog.json"
        if self.state != STATE or not file.is_file() or self.lock.locked():
            return None
        data = json.loads(file.read_text())
        req = dict(data, kind="direct_voice", voice_live=True)
        if not pending(req):
            return None
        async with self.preload(poll=True) as child:
            raw, _ = await asyncio.wait_for(child.communicate(json.dumps(req).encode()), 12)
            result = json.loads(raw)
            if child.returncode or result.get("root_session_id") != data["root_session_id"]:
                raise RuntimeError("invalid response scope")
            if result.get("answer"):
                return spoken(result["answer"])


async def progress_notice(started):
    # Silence, keywords and elapsed model time are not proof of work.
    await started.wait()
    return 5.0, "Работаю над запросом. Это может занять немного времени."


class SpeechBuffer:
    """One private first-clause buffer per turn. Only an exact verified match can use it."""

    def __init__(self, worker):
        self.worker = worker
        self.job = None
        self.expected = None

    async def prepare(self, text):
        started = time.monotonic()
        try:
            return await speaker_chunk(self.worker, text)
        except Exception:
            return None
        finally:
            LOG.info("speech preparation %.3f", time.monotonic() - started)

    def offer(self, group, text):
        if text is None:
            self.expected = None
        elif self.job is None:
            self.expected = text
            self.job = group.create_task(self.prepare(text))

    async def render(self, text):
        if self.expected == text and self.job is not None:
            self.expected = None
            pcm = await self.job
            if pcm:
                LOG.info("speech buffer matched")
                return pcm
        return await speaker_chunk(self.worker, text)


class Conversation:
    def __init__(self, ws, agent, stt, tts, *, away=False):
        self.drain_margin = DRAIN_MARGIN + (0.50 if away else 0.0)
        self.ws, self.agent, self.stt, self.tts = ws, agent, stt, tts
        self.sid = uuid.uuid4().hex
        self.task = None
        self.finishing = False
        self.pending = None
        self._early_asr = None
        self.discarded = set()
        self.pauses = pause_settings(STATE / "dialog-timing.json")
        self.draft = None
        self.follow = deque()
        self.follow_task = None
        self.follow_vad = EnergyVad()
        self.follow_pcm = bytearray()
        self.progressive = None
        self.follow_asr = None
        self.follow_touched = 0.0
        self.follow_overflow = False
        self.camera_interrupted = asyncio.Event()
        self.quiet = asyncio.Event()
        self.quiet.set()
        self.ending = False
        self.progress_listen = False
        self.mode = "auto"
        self.interrupted_at = None
        self.sent_frames = 0
        self.listening = self.speaking = False
        self.decoder = Decoder()
        self.camera = None
        self.screen = Screen(self.send)
        album = None
        if isinstance(agent, ProfileAgent) and agent.state == STATE:
            from voice_album import Album
            from voice_photo_actions import _ROBOT

            album = Album(_ROBOT)
        self.recent = RecentFrame(album)
        self.speaker = None
        self.warming = None
        self.imports = ImportSlot()
        self.incoming = None
        self.poll_task = None
        self.next_poll = 0
        self.touched = time.monotonic()
        self.reset()

    async def _caption(self, text):
        if (
            self.screen.firmware in SCREEN_VERSIONS
            and self.listening
            and not self.speaking
            and not self.ending
            and not self.ws.closed
        ):
            await self.send("stt", text=text.rstrip(" .?!,…") + "…")

    def _stop_blocks(self):
        if self.progressive:
            self.progressive.close()
            self.progressive = None

    def reset(self):
        self._stop_blocks()
        self.over_limit = False
        self._invalidate()
        self.vad = EnergyVad()
        self.pcm = bytearray()
        self.extended = False
        self.prior = ""
        self.interim = ""

    def _invalidate(self):
        """Invalidation is synchronous. Even a late STT result cannot dispatch."""
        pending, self.pending = self.pending, None
        early, self._early_asr = self._early_asr, None
        for task in (pending, early):
            if task and not task.done():
                # Cancelling the candidate can already have cancelled its await.
                if not task.cancelling():
                    task.cancel()
                self.discarded.add(task)
                task.add_done_callback(self.discarded.discard)

    async def _recognize(self, pcm, quiet_ms, *, early=False):
        """Only transcribe. An early result must never dispatch or touch the screen."""
        started = time.monotonic()
        status = "cancelled"
        try:
            question = await asyncio.wait_for(self.stt(pcm), 22)
            status = "ok" if question else "empty"
            return question, None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            status = "error"
            return "", type(exc).__name__
        finally:
            if self.stt is transcribe:
                LOG.info(
                    "whisper quiet_ms=%d elapsed=%.3f early=%d result=%s",
                    quiet_ms,
                    time.monotonic() - started,
                    early,
                    status,
                )

    async def _explicit_end(self, pcm, blocks):
        """The socket reader must remain available for abort and disconnect."""
        job = asyncio.current_task()
        now = time.monotonic()
        question, error = await blocks.finish(pcm)
        if (
            self.pending is job
            and blocks is self.progressive
            and not self.busy()
            and not self.ending
            and not self.ws.closed
        ):
            self.pending = None
            self.submit((question, now, error), pcm=pcm)

    async def _candidate(self, pcm, now, quiet_ms):
        job = asyncio.current_task()
        early = self._early_asr
        question = ""
        blocks = self.progressive
        if blocks:
            question, error = await blocks.finish(pcm)
        elif early is not None:
            question, error = await early
            if job is not self.pending:
                return
            self._early_asr = None
        # Recheck an empty/failed early result on the full candidate, but don't
        # double a slow recognizer's timeout if the normal pause already elapsed.
        if not blocks and (
            early is None or (not question and time.monotonic() - now < self.pauses[0] - CANDIDATE)
        ):
            question, error = await self._recognize(pcm, quiet_ms)
        if job is not self.pending:
            return
        interrupted, self.interrupted_at = self.interrupted_at, None
        # A brief echo on reopening can be transcribed as a subtitle.
        # Never discard a continuation or an ordinary request.
        if (
            interrupted is not None
            and 0 <= now - interrupted <= 1.6
            and len(pcm) <= int(1.6 * RATE)
            and self.mode == "auto"
            and not self.extended
            and not self.vad.rising
            and re.fullmatch(r"продолжение следует(?:\.{3}|…)", question.strip(), re.I)
        ):
            self.pending = None
            self.reset()
            await self._drop_preload()
            return
        if end_conversation(question):
            self.pending = None
            await self._end_voice()
            return
        self.interim = question
        duration = turn_pause(question, self.pauses, blocks is not None, seconds=len(pcm) / RATE)
        LOG.info("candidate stt %.2f pause=%.2f", time.monotonic() - now, duration)
        # STT and the minimum quiet interval overlap. Silence need not produce
        # any more packets. A possible new onset gets time to cross hysteresis.
        deadline = now + duration - CANDIDATE
        if (
            self.screen.firmware in SCREEN_VERSIONS
            and question
            and duration > self.pauses[0]
            and deadline - time.monotonic() > 0.22
            and not self.ws.closed
        ):
            # Local subtitle only. Still listening, no agent/camera call yet.
            with contextlib.suppress(Exception):
                await self._caption(subtitle(question) if blocks else question[:990])
        await asyncio.sleep(max(0, deadline - time.monotonic()))
        if self.warming:
            await asyncio.gather(asyncio.shield(self.warming[1]), return_exceptions=True)
        for _ in range(5):
            if not self.vad.rising:
                break
            await asyncio.sleep(0.04)
        if (
            job is not self.pending
            or not self.listening
            or self.busy()
            or self.vad.active
            or self.ws.closed
        ):
            return
        self.pending = None
        self.submit((question, now, error), pcm=pcm)

    async def send(self, kind, **fields):
        await self.ws.send_json(
            dict(type=kind, session_id=self.sid, **fields),
            dumps=lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":")),
        )

    async def _prime_speech(self):
        # Start loading at hello, with no API call or speech. Keep at most one
        # model for this connection. Discard it on disconnect / voice change.
        if self.tts is not synthesize:
            return
        voice = selected_voice()
        if self.speaker and (self.speaker.voice != voice or not self.speaker.usable()):
            await self._release_speech()
        if voice == "eugene" and self.speaker is None:
            self.speaker = await WarmSilero(voice).__aenter__()

    async def _release_speech(self):
        speaker, self.speaker = self.speaker, None
        if speaker is not None:
            await speaker.__aexit__(None, None, None)

    async def _warm(self, stack):
        await self._prime_speech()
        worker = self.speaker
        if self.tts is synthesize and worker is None:
            worker = await stack.enter_async_context(WarmSilero("aidar"))
        proc = (
            await self.imports.take(stack, self.agent)
            if isinstance(self.agent, ProfileAgent)
            else None
        )
        return worker, proc

    def _prepare(self):
        if self.warming is None:
            stack = contextlib.AsyncExitStack()
            self.warming = stack, asyncio.create_task(self._warm(stack))

    def _prime_next(self):
        # Only a real, queued utterance earns one preloaded worker. It reads
        # neither the next prompt nor session history until the prior answer ends.
        if (
            self.follow
            and not self.ending
            and self.mode == "auto"
            and self.warming is None
            and isinstance(self.agent, ProfileAgent)
            and self.agent.state == STATE
        ):
            self._prepare()
            LOG.info("preparing next voice worker")

    async def _drop_preload(self):
        if self.warming:
            stack, task = self.warming
            self.warming = None
            await asyncio.gather(task, return_exceptions=True)
            await stack.aclose()

    async def finish_turn(self, pcm, result=None, extended=False, prior="", limit=False):
        now = result[1] if result else time.monotonic()
        self._prepare()
        stack, task = self.warming
        self.warming = None
        self._prime_next()
        try:
            async with stack:
                try:
                    await self._reply(pcm, now, task, result, extended, prior, limit)
                finally:
                    # Cancellation may arrive while the screen update is still pending.
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        finally:
            self.finishing = False

    async def _reply(self, pcm, now, task, result=None, extended=False, prior="", limit=False):
        stage = "init"
        try:
            await self.screen.face("thinking")
            worker, engine = await task
            stage = "stt"
            if result and result[2]:
                raise RuntimeError("speech recognition failed")
            question = (
                result[0]
                if result
                else ("" if limit else await asyncio.wait_for(self.stt(pcm), 22))
            )
            if end_conversation(question):
                await self._end_voice()
                return
            long_voice = len(pcm) >= LONG_START
            guard = clarification(question, extended, prior, limit, long_voice=long_voice)
            caption = subtitle(question) if long_voice else question[:1000]
            if guard:
                if question:
                    await self.send("stt", text=caption)
                stage = "tts"
                await self.play(guard, worker=worker, started=now, face="confused")
                return
            if not question:
                LOG.info("speech ignored")
                self.listening = True
                await self.screen.face("happy", listen=True)
                return
            LOG.info("stt ok %.2f", time.monotonic() - now)
            await self.send("stt", text=caption)
            display_request = display_intent(question)
            stage = "agent"
            if display_request:
                receipt, face = await self.screen.apply(display_request)
                stage = "tts"
                await self.play(receipt, worker=worker, started=now, face=face)
            elif engine is None:
                answer = await self.agent.ask(question)
                stage = "tts"
                await self.play(answer, worker=worker, started=now)
            elif long_voice and (len(question) > 370 or len(pcm) >= 45 * RATE):
                # Keep multi-part dictation together. The camera dispatcher
                # must never act on an isolated phrase from the transcript.
                await self.stream_reply(
                    question, engine, worker, now, None, pcm=pcm, long_voice=True
                )
            else:
                timing = {}
                if isinstance(self.agent, ProfileAgent) and self.agent.state == STATE:
                    # The timer belongs to the spoken turn, not the time we
                    # dequeue it or finish transcribing it.
                    ended = (result[3] if len(result) > 3 else now - CANDIDATE) if result else now
                    timing = dict(
                        ended=ended,
                        interrupted=self.camera_interrupted,
                        view_key=getattr(engine, "watcher_view_key", None),
                        connected=lambda: not (
                            self.ending
                            or self.ws.closed
                            or self.follow_vad.rising
                            or not self.quiet.is_set()
                        ),
                    )
                photo, receipt = await prepare(question, self.camera, self.recent, **timing)
                visual = self.recent.last_command
                if visual is not None:
                    # On this board SetEmotion hides the hardware JPEG preview.
                    self.screen.preview = bool(visual[1] and self.recent.get() is not None)
                    LOG.info(
                        "visual command=%s new=%s frame=%s",
                        visual[0],
                        visual[1],
                        self.recent.get() is not None,
                    )
                if receipt:
                    LOG.info("camera local response")
                    stage = "tts"
                    await self.play(receipt, worker=worker, started=now)
                else:
                    await self.stream_reply(question, engine, worker, now, photo, pcm=pcm)
            LOG.info("playback sent %.2f", time.monotonic() - now)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if isinstance(exc, ExceptionGroup) and exc.subgroup(RenderFailure):
                stage = "tts"
                if self.speaking and not self.ws.closed:
                    with contextlib.suppress(Exception):
                        await self.screen.face("sad")
                        await self.send(
                            "tts",
                            state="sentence_start",
                            text="Не удалось озвучить ответ до конца.",
                        )
            LOG.warning("turn failed stage=%s error=%s", stage, type(exc).__name__)
            if not self.ws.closed and not self.speaking:
                msg = {
                    "init": "Не удалось открыть голосовой канал.",
                    "stt": "Не удалось разобрать речь. Повтори, пожалуйста.",
                    "agent": "Связь прервалась. Если это поручение, проверь доску перед повтором.",
                    "tts": "Не удалось воспроизвести ответ.",
                }[stage]
                with contextlib.suppress(Exception):
                    if stage != "tts":
                        await self.play(msg, face="sad")
                    else:
                        await self.screen.face("sad")
                        await self.send("tts", state="start")
                        self.speaking = True
                        await self.send("tts", state="sentence_start", text=msg)
        finally:
            # The board reopens the microphone immediately on tts/stop. Our
            # process cleanup can take longer than the network round trip.
            self.finishing = True
            if self.speaking and not self.ws.closed:
                with contextlib.suppress(Exception):
                    await self.send("tts", state="stop")
            self.speaking = False
            self.touched = time.monotonic()
            if self.mode == "realtime":
                self.listening = True
                if not self.ws.closed:
                    with contextlib.suppress(Exception):
                        await self.screen.face("happy", listen=True)
            self.reset()

    async def stream_reply(
        self, question, engine, worker, now, photo, *, pcm=None, long_voice=False
    ):
        # Three independent stages. Bounded synthesis queue, single PCM/Opus timeline.
        words = asyncio.Queue()
        frames = asyncio.Queue(maxsize=2)
        buffer = SpeechBuffer(worker)

        async def generate():
            n = 0
            started = asyncio.Event()
            # Only an explicitly incomplete fragment can reopen, only briefly.
            # Anchor the absolute deadline at the first quiet boundary so child
            # startup, a second ready event or a slow provider cannot extend it.
            opens = bool(
                pcm
                and len(pcm) < LONG_START
                and self.mode == "auto"
                and not photo
                and wait_seconds(question, self.pauses) > self.pauses[0]
            )
            closes = now + self.pauses[1] - CANDIDATE + OPEN_GRACE
            loop = asyncio.get_running_loop()
            requested = loop.time()
            ready = False
            limit = asyncio.timeout_at(requested + NO_ACTION_LIMIT if photo is None else None)

            def phase(event):
                nonlocal ready
                if event == "onset":
                    return self.draft is not None and self.draft.vad.rising
                # Only the first authenticated voice_ready from the worker can
                # change the budget. Local listening and previews are speculative.
                if (
                    event == "ready"
                    and not ready
                    and photo is None
                    and not n
                    and not started.is_set()
                    and not limit.expired()
                    and limit.when() is not None
                    and loop.time() < limit.when()
                ):
                    ready = True
                    limit.reschedule(requested + READY_REPLY_LIMIT)
                    LOG.info("voice worker ready %.3f", loop.time() - requested)
                if event in ("ready", "listening"):
                    if (
                        opens
                        and time.monotonic() < closes
                        and self.draft is None
                        and not started.is_set()
                    ):
                        self.draft = OpenDraft(pcm, question, EnergyVad(), closes)
                else:
                    self.draft = None
                if event == "tool":
                    if (
                        self.ws.closed
                        or self.ending
                        or limit.expired()
                        or (self.task and self.task.cancelling())
                    ):
                        raise asyncio.CancelledError
                    limit.reschedule(None)
                    started.set()
                    LOG.info("tool start received")

            def emit(text):
                nonlocal n
                if not n:
                    if not limit.expired():
                        limit.reschedule(None)
                    LOG.info("first clause %.2f", time.monotonic() - now)
                n += 1
                words.put_nowait((text, expression(text, photo=photo) if n == 1 else None))

            async def notice():
                delay, phrase = await progress_notice(started)
                await asyncio.sleep(delay)
                # The final reply can arrive while the microphone is still open.
                # Its arrival cancels this timer before any notice reaches Opus.
                await self.quiet.wait()
                if n == 0:
                    words.put_nowait((phrase, "thinking"))

            async def hint():
                await asyncio.sleep(WAIT_HINT)
                if (
                    not started.is_set()
                    and not n
                    and not self.speaking
                    and not self.ending
                    and self.screen.firmware in SCREEN_VERSIONS
                    and not self.ws.closed
                ):
                    # Caption only. Do not switch the board to TTS, block audio,
                    # or claim an action is underway.
                    await self.send("tts", state="sentence_start", text="Жду ответ…")
                    LOG.info("still waiting for reply")

            timer = asyncio.create_task(notice())
            visual_timer = asyncio.create_task(hint())
            try:
                extra = {}
                if isinstance(self.agent, ProfileAgent) and self.agent.state == STATE:
                    extra = dict(phase=phase, firmware=self.screen.firmware)
                    if long_voice:
                        extra["long_voice"] = True
                    if photo is None:
                        # The new child cannot invoke a tool before our acknowledgement.
                        if self.tts is synthesize and worker is not None:
                            extra["preview"] = lambda text: buffer.offer(group, text)
                        phase("listening")
                try:
                    async with limit:
                        answer = await self.agent.ask(
                            question, engine, emit=emit, photo=photo, **extra
                        )
                except TimeoutError:
                    if not limit.expired() or started.is_set() or n:
                        raise
                    self.draft = None
                    LOG.warning(
                        "no response before first tool deadline stage=%s elapsed=%.2f",
                        "reply" if ready else "startup",
                        loop.time() - requested,
                    )
                    message = (
                        "Не успел закончить ответ за полминуты."
                        if ready
                        else "Ответ не пришёл вовремя."
                    )
                    words.put_nowait((message, "sad"))
                    words.put_nowait(None)
                    return
                if photo and photo.get("mode") == "view" and answer:
                    self.recent.remember(photo, question, answer)
            except Exception:
                if n:
                    words.put_nowait(("Ответ оборвался. Не удалось проверить его до конца.", "sad"))
                else:
                    words.put_nowait(
                        (
                            "Не получил подтверждённый ответ. Если это поручение, проверь его статус перед повтором.",
                            "sad",
                        )
                    )
                LOG.warning("agent reply failed")
                words.put_nowait(None)
                return
            finally:
                self.draft = None
                timer.cancel()
                visual_timer.cancel()
                await asyncio.gather(timer, visual_timer, return_exceptions=True)
            if not n:
                raise ValueError("empty answer")
            LOG.info("agent ok %.2f chunks=%d", time.monotonic() - now, n)
            words.put_nowait(None)

        async def render():
            stream = OpusStream()
            failure = None
            try:
                while (piece := await words.get()) is not None:
                    text, face = piece
                    try:
                        if self.tts is synthesize:
                            pcm = await buffer.render(text)
                        else:
                            pcm = await asyncio.wait_for(self.tts(text), 25)
                        if not pcm:
                            raise ValueError("Empty speech")
                    except Exception as exc:
                        # Deliver the failure in order, after the encoder tail.
                        # Raising here would cancel the sender mid-sentence.
                        LOG.warning("local synthesis failed error=%s", type(exc).__name__)
                        if face == "thinking":
                            continue
                        failure = RenderFailure()
                        break
                    if face == "thinking" and (words.qsize() or not self.quiet.is_set()):
                        # Do not play a notice overtaken by the actual answer.
                        continue
                    packets = await asyncio.to_thread(stream.feed, pcm + bytes(4800))
                    await frames.put((text, packets, face))
                await frames.put(("", stream.feed(b"", final=True), None))
                await frames.put(failure)
            finally:
                stream.close()

        async with asyncio.TaskGroup() as group:
            group.create_task(generate())
            group.create_task(render())
            await self._transmit(frames, now)

    async def play(self, text, worker=None, started=None, *, face=None):
        if self.tts is synthesize:
            pcm = await speaker_chunk(worker or self.speaker, text)
        else:
            pcm = await asyncio.wait_for(self.tts(text), 27)
        frames = asyncio.Queue()
        frames.put_nowait(
            (text, await asyncio.to_thread(encode_frames, pcm), face or expression(text))
        )
        frames.put_nowait(None)
        await self._transmit(frames, started)

    async def _transmit(self, frames, started):
        count = 0
        speech_sent = False
        deadline = None
        stalls = 0
        while (part := await frames.get()) is not None:
            if isinstance(part, RenderFailure):
                if count:
                    await asyncio.sleep(max(0, deadline + self.drain_margin - time.monotonic()))
                raise part
            text, packets, face = part
            if not packets:
                continue
            if not count:
                # The board is still sending its microphone until tts/start.
                # Don't cut off another question or talk over a local stop.
                while not self.quiet.is_set():
                    try:
                        await asyncio.wait_for(self.quiet.wait(), 12)
                    except TimeoutError:
                        if time.monotonic() - self.follow_touched < 12:
                            continue
                        self._clear_follow_recording()
                        LOG.warning("next speech stalled")
                if self.ending or self.ws.closed:
                    raise asyncio.CancelledError
            if face:
                await self.screen.face(face)
            if not count:
                self.sent_frames = 0
                await self.send("tts", state="start")
                self.speaking = True
            if text:
                await self.send("tts", state="sentence_start", text=text)
            if not count:
                await asyncio.sleep(0.11)
                deadline = time.monotonic()
            for packet in packets:
                # Estimate when the last queued packet will finish. If the
                # socket stalls, resume at real time without a catch-up burst.
                await asyncio.sleep(max(0, deadline - SEND_AHEAD - time.monotonic()))
                await self.ws.send_bytes(packet)
                sent = time.monotonic()
                if count and sent - deadline > 0.02:
                    stalls += 1
                deadline = max(sent, deadline) + FRAME_SECONDS
                self.sent_frames += 1
                if (
                    not count
                    and face != "thinking"
                    and self.mode == "auto"
                    and self.warming is None
                    and self.tts is synthesize
                    and isinstance(self.agent, ProfileAgent)
                    and self.agent.state == STATE
                    and not self.ending
                    and not self.ws.closed
                ):
                    self.imports.start(self.agent)
                if face != "thinking" and not speech_sent and started is not None:
                    LOG.info("reply packet from candidate %.3f", time.monotonic() - started)
                    speech_sent = True
                if count == 0 and started is not None:
                    if face == "thinking":
                        LOG.info("spoken progress %.2f", time.monotonic() - started)
                    LOG.info("first audio %.2f", time.monotonic() - started)
                count += 1
            if (
                face == "thinking"
                and self.mode == "auto"
                and self.screen.firmware in SCREEN_VERSIONS
                and frames.empty()
            ):
                await asyncio.sleep(max(0, deadline + self.drain_margin - time.monotonic()))
                if frames.empty() and not self.ending and not self.ws.closed:
                    # An interim voice notice is a complete audio segment. Free the
                    # board microphone while the original work continues.
                    self.progress_listen = True
                    self.speaking = False
                    await self.send("tts", state="stop")
                    count = 0
                    await asyncio.sleep(0.12)
        if count == 0:
            raise ValueError("empty audio")
        await asyncio.sleep(max(0, deadline + self.drain_margin - time.monotonic()))
        LOG.info(
            "playback drained frames=%d audio=%.2f stalls=%d", count, count * FRAME_SECONDS, stalls
        )

    def busy(self):
        return self.task is not None and not self.task.done()

    async def _join_tail(self):
        # The receive loop owns command ordering. Leave any following audio
        # queued on the socket until cleanup can no longer reset the new VAD.
        task = self.task
        if self.finishing and task and not task.done():
            await asyncio.gather(asyncio.shield(task), return_exceptions=True)

    def _clear_follow_recording(self):
        if self.follow_asr:
            self.follow_asr.close()
            self.follow_asr = None
        self.follow_overflow = False
        task, self.follow_task = self.follow_task, None
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            self.discarded.add(task)
            task.add_done_callback(self.discarded.discard)
        self.follow_pcm = bytearray()
        self.follow_vad = EnergyVad()
        self.quiet.set()

    async def _end_voice(self):
        # "Выключись" ends this conversation, never power or an external job.
        self.ending = True
        self.listening = False
        self.draft = None
        self.follow.clear()
        self._clear_follow_recording()
        LOG.info("voice session ended locally")
        if not self.ws.closed:
            await self.ws.close()

    async def _next_candidate(self, pcm, now):
        task = asyncio.current_task()
        try:
            blocks = self.follow_asr
            if blocks:
                text, error = await blocks.finish(pcm)
                if error:
                    text = ""
            else:
                text = await asyncio.wait_for(self.stt(pcm), 6)
            if task is not self.follow_task or self.ending or self.ws.closed:
                return
            if end_conversation(text):
                await self._end_voice()
                return
            if not text and not blocks:
                return
            pause = turn_pause(text, self.pauses, blocks is not None, seconds=len(pcm) / RATE)
            deadline = now + pause - CANDIDATE
            await asyncio.sleep(max(0, deadline - time.monotonic()))
            for _ in range(5):
                if not self.follow_vad.rising:
                    break
                await asyncio.sleep(0.04)
            if task is not self.follow_task or self.ws.closed or self.ending:
                return
            if len(self.follow) < FOLLOW_LIMIT:
                self.follow.append((now, pcm, text))
                self._prime_next()
                LOG.info("separate question queued depth=%d", len(self.follow))
            else:
                LOG.warning("separate question queue full")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning("next question recognition failed %s", type(exc).__name__)
        finally:
            if self.follow_task is task:
                self._clear_follow_recording()

    def _next_audio(self, pcm):
        self.follow_touched = time.monotonic()
        # Do not capture the robot's own response. Each turn gets its own audio.
        self.follow_pcm.extend(pcm)
        state = self.follow_vad.feed(pcm)
        if state == "start":
            self.camera_interrupted.set()
            self.quiet.clear()
            job, self.follow_task = self.follow_task, None
            if job and not job.done():
                job.cancel()
                self.discarded.add(job)
                job.add_done_callback(self.discarded.discard)
        if (
            self.follow_overflow
            or len(self.follow_pcm) - self.follow_vad.quiet_ms * BYTES_PER_MS > MAX_SPEECH + PREROLL
        ):
            if self.follow_asr:
                self.follow_asr.close()
                self.follow_asr = None
            self.follow_overflow = True
            self.follow_pcm.clear()
            if state == "end":
                if len(self.follow) < FOLLOW_LIMIT:
                    self.follow.append((time.monotonic(), b"", None))
                self._clear_follow_recording()
            return
        if len(self.follow_pcm) >= LONG_START and state != "silence":
            if self.follow_asr is None:
                self.follow_asr = LongSpeech(self._recognize, self.discarded)
            self.follow_asr.feed(self.follow_pcm, self.follow_vad.quiet_ms)
        if state == "end":
            self.follow_task = asyncio.create_task(
                self._next_candidate(bytes(self.follow_pcm), time.monotonic())
            )
        elif state == "silence" and not self.follow_task:
            del self.follow_pcm[:-PREROLL]

    def _serve_follow(self):
        while self.follow:
            stamp, pcm, text = self.follow.popleft()
            age = time.monotonic() - stamp
            if age > FOLLOW_TTL:
                LOG.warning("expired separate question")
                continue
            LOG.info("answering separate question after %.2f", age)
            if text is None:
                self.submit(pcm=pcm, limit=True)
            else:
                self.submit(
                    (text, time.monotonic(), None if text else "Incomplete", stamp - CANDIDATE),
                    pcm=pcm,
                )
            break

    async def abort(self):
        self._stop_blocks()
        self.progress_listen = False
        self.follow.clear()
        self._clear_follow_recording()
        self._invalidate()
        self.draft = None
        await self._join_tail()
        if self.busy():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.task = None
        if self.discarded:
            await asyncio.gather(*self.discarded, return_exceptions=True)
        await self._drop_preload()
        await self.imports.close()
        self.reset()
        self.listening = False

    def submit(self, result=None, *, pcm=None, limit=False):
        self._invalidate()
        if self.busy():
            return
        self.listening = False
        self.touched = time.monotonic()
        self.camera_interrupted = asyncio.Event()
        if self.follow:
            self.camera_interrupted.set()
        self.task = asyncio.create_task(
            self.finish_turn(
                bytes(self.pcm) if pcm is None else pcm, result, self.extended, self.prior, limit
            )
        )
        self.reset()

    def audio(self, data):
        if not self.listening or self.busy() or not 0 < len(data) <= 4096:
            return
        pcm = self.decoder.decode(data)
        self.pcm.extend(pcm)
        state = self.vad.feed(pcm)
        # A 120 ms Opus packet is shorter than this threshold. Any voiced
        # block during speculation therefore invalidates even a finished result.
        early_ms = 300
        if self._early_asr and not self.pending and self.vad.quiet_ms < early_ms:
            self._invalidate()
        if state in ("start", "voice"):
            if self.pending:
                self._invalidate()
                self.extended = True
                self.prior = self.interim or self.prior
                self.interim = ""
                LOG.info("continued before dispatch")
            self._prepare()
            self.touched = time.monotonic()
        if (
            self.over_limit
            or len(self.pcm) - self.vad.quiet_ms * BYTES_PER_MS > MAX_SPEECH + PREROLL
            or (self.mode == "manual" and len(self.pcm) > MAX_SPEECH + 5 * RATE)
        ):
            # Drain an overlong turn until its endpoint. Neither the prefix
            # nor the remainder may turn into an independent command.
            if not self.over_limit:
                LOG.info("long speech limit reached")
                self._invalidate()
                self._stop_blocks()
                self.over_limit = True
            self.pcm.clear()
            if state == "end" and self.mode != "manual":
                self.submit(limit=True)
            return
        if len(self.pcm) >= LONG_START and state != "silence":
            if self.progressive is None:
                self.progressive = LongSpeech(self._recognize, self.discarded, self._caption)
                if self._early_asr is not None:
                    self._invalidate()
            self.progressive.feed(self.pcm, self.vad.quiet_ms)
        if state == "end" and self.mode != "manual":
            # Keep the speculative task owned by this conversation until it is
            # consumed, even if abort arrives before _candidate starts running.
            self.pending = asyncio.create_task(
                self._candidate(bytes(self.pcm), time.monotonic(), self.vad.quiet_ms)
            )
        elif (
            state == "voice"
            and self.progressive is None
            and self.mode == "auto"
            and self.stt is transcribe
            and self._early_asr is None
            and self.vad.quiet_ms >= early_ms
        ):
            self._early_asr = asyncio.create_task(
                self._recognize(bytes(self.pcm), self.vad.quiet_ms, early=True)
            )
        elif state == "silence" and self.mode != "manual" and not self.pending:
            del self.pcm[:-PREROLL]

    async def receive_audio(self, data):
        if not 0 < len(data) <= 4096:
            return
        if self.mode == "realtime" and self.finishing:
            await self._join_tail()
        if self.ending:
            return
        if not self.busy():
            self.audio(data)
            return
        if self.mode != "auto" or self.speaking or self.finishing:
            return
        draft = self.draft
        pcm = self.decoder.decode(data)
        if draft is None or time.monotonic() >= draft.expires:
            self.draft = None
            self._next_audio(pcm)
            return
        if not draft.feed(pcm):
            return
        # The authenticated single-use child waits for the tool acknowledgement.
        # Cancel synchronously, and finish cleanup before rebuilding the draft.
        # The websocket retains subsequent packets while the old child exits.
        self.draft = None
        task = self.task
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.task = None
        if self.ws.closed:
            return
        self.reset()
        self.listening = True
        self.extended = True
        self.prior = draft.question
        self.vad = draft.vad
        self.pcm = bytearray(draft.prefix) + draft.tail
        self.touched = time.monotonic()
        LOG.info("continued during thinking before tool")
        self._prepare()
        await self.screen.face("happy", listen=True)

    async def command(self, cmd):
        kind = cmd.get("type")
        if kind == "mcp" and self.camera and cmd.get("session_id", self.sid) in ("", self.sid):
            old = self.camera.stage
            self.screen.handle(old, cmd.get("payload"))
            await self.camera.handle(cmd)
            if old != self.camera.stage:
                LOG.info("camera discovery %s", self.camera.stage)
        elif kind == "abort":
            # During automatic playback the wake detector can hear
            # the loudspeaker. Wheel and touch interrupts have no reason.
            wake = cmd.get("reason") == "wake_word_detected"
            ignore = (
                wake
                and self.speaking
                and self.mode == "auto"
                and self.screen.firmware in (None, *SCREEN_VERSIONS)
            )
            source = "wake" if wake else ("other" if "reason" in cmd else "untagged")
            LOG.info(
                "abort source=%s action=%s speaking=%d frames=%d",
                source,
                "continue" if ignore else "stop",
                self.speaking,
                self.sent_frames if self.speaking else 0,
            )
            if ignore:
                return
            if self.speaking:
                self.interrupted_at = time.monotonic()
            await self.abort()
        elif kind == "listen":
            state = cmd.get("state")
            if state == "start":
                self._invalidate()
                if self.finishing and self.busy():
                    LOG.info("listen queued during cleanup")
                    await self._join_tail()
                if self.busy() and self.progress_listen:
                    self.progress_listen = False
                    if not self.speaking:
                        await self.screen.face("thinking", listen=True)
                    LOG.info("listening after progress")
                    return
                if self.busy():
                    LOG.info("listen ignored during active reply")
                    return
                if not self.follow or cmd.get("mode", "auto") != "auto":
                    await self._drop_preload()
                self.progress_listen = False
                self.mode = cmd.get("mode", "auto")
                self.reset()
                self.listening = True
                self.touched = time.monotonic()
                self._clear_follow_recording()
                LOG.info("listening")
                await self.screen.face("happy", listen=True)
                if self.mode == "auto" and not self.ending:
                    self._serve_follow()
                    if not self.busy() and self.warming:
                        await self._drop_preload()
            elif state == "stop" and self.listening:
                pending = self.pending is not None
                self._invalidate()
                if self.over_limit:
                    self.submit(limit=True)
                elif len(self.pcm) >= 8000 and (
                    self.vad.active or pending or self.mode == "manual"
                ):
                    if self.progressive:
                        self.listening = False
                        self.pending = asyncio.create_task(
                            self._explicit_end(bytes(self.pcm), self.progressive)
                        )
                    else:
                        self.submit()
                else:
                    self.listening = False
                    await self._drop_preload()
                    self.reset()
            # Wake-word frames are discarded before 'start'.
        elif kind == "goodbye":
            self._stop_blocks()
            self._invalidate()
            await self.ws.close()

    async def _notify(self, text):
        try:
            await self.play(text)
            self.agent.recent_verified = time.monotonic() + 100, text[:800]
            LOG.info("consultation audio sent")
        except Exception:
            LOG.warning("consultation audio failed")
        finally:
            self.finishing = True
            if self.speaking and not self.ws.closed:
                with contextlib.suppress(Exception):
                    await self.send("tts", state="stop")
            self.speaking = False
            self.reset()
            self.touched = time.monotonic()
            self.listening = self.mode == "realtime"
            if self.listening and not self.ws.closed:
                with contextlib.suppress(Exception):
                    await self.screen.face("happy", listen=True)
            self.finishing = False

    def _check_result(self):
        # Never seize a speaking user's microphone. Only deliver to a still-active
        # conversation, at an idle boundary. Manual readback survives disconnection.
        if not isinstance(self.agent, ProfileAgent) or self.agent.state != STATE:
            return
        if self.poll_task and self.poll_task.done():
            try:
                self.incoming = self.poll_task.result()
            except Exception:
                LOG.warning("consultation check failed")
            self.poll_task = None
        if (
            not self.listening
            or self.busy()
            or self.pending
            or self.warming
            or self.vad.active
            or self.vad.rising
            or self.mode == "manual"
            or time.monotonic() - self.touched < 1.25
        ):
            return
        if self.incoming:
            self.listening = False
            self.task = asyncio.create_task(self._notify(self.incoming))
            self.incoming = None
        elif self.poll_task is None and time.monotonic() >= self.next_poll:
            self.next_poll = time.monotonic() + 9
            self.poll_task = asyncio.create_task(self.agent.poll())

    async def run(self):
        try:
            hello = await asyncio.wait_for(self.ws.receive_json(), 8)
            if not isinstance(hello, dict) or hello.get("type") != "hello":
                return
            audio = hello.get("audio_params") or {}
            if (
                audio.get("format", "opus") != "opus"
                or audio.get("sample_rate", 16000) != 16000
                or audio.get("channels", 1) != 1
            ):
                raise ValueError("audio format")
            await self.send(
                "hello",
                version=1,
                transport="websocket",
                audio_params=dict(format="opus", sample_rate=24000, channels=1, frame_duration=60),
            )
            LOG.info("voice hello")
            await self._prime_speech()
            if self.camera and (hello.get("features") or {}).get("mcp") is True:
                await self.camera.start()
            while not self.ws.closed:
                self._check_result()
                if not self.busy() and time.monotonic() - self.touched > 55:
                    break
                try:
                    m = await self.ws.receive(timeout=3)
                except asyncio.TimeoutError:
                    continue
                if m.type == WSMsgType.TEXT:
                    command = json.loads(m.data)
                    if isinstance(command, dict):
                        await self.command(command)
                elif m.type == WSMsgType.BINARY:
                    await self.receive_audio(m.data)
                else:
                    break
        finally:
            self._invalidate()
            if self.poll_task:
                self.poll_task.cancel()
                await asyncio.gather(self.poll_task, return_exceptions=True)
            if self.camera:
                self.camera.close()
            await self.abort()
            await self._release_speech()
            self.recent.clear()
            if isinstance(self.agent, ProfileAgent):
                self.agent.recent_verified = None
            self.decoder.close()


class Service:
    def __init__(self, config, agent, stt=transcribe, tts=synthesize, *, mobile=None):
        self.cfg = config
        self.agent, self.stt, self.tts = agent, stt, tts
        self.active = False
        self.token = hmac.new(
            config["pair"].encode(), b"watcher-session-v1", hashlib.sha256
        ).hexdigest()
        self.network = ipaddress.ip_network(config["host"] + "/24", strict=False)
        self.route = "/xiaozhi/ota/" + config["pair"] + "/"
        self.app = web.Application(client_max_size=32768)
        self.cameras = CameraServer(config, self.network)
        self.cameras.install(self.app)
        for path in (self.route, self.route.rstrip("/")):
            self.app.router.add_get(path, self.ota, allow_head=False)
            self.app.router.add_post(path, self.ota)
        self.app.router.add_get(VOICE_PATH, self.voice, allow_head=False)
        self.mobile = mobile
        self.mobile_ready = False
        self.mobile_app = None
        if mobile and not hmac.compare_digest(mobile.token, self.token):
            self.mobile_cameras = CameraServer(
                config, ipaddress.ip_network(LOOPBACK + "/32"), https_host=mobile.hostname
            )
            self.mobile_app = mobile_app(mobile, self.voice, self.mobile_cameras)
            attach_origin(self)
        elif mobile:
            LOG.warning("mobile disabled: independent credentials required")

    def check(self, r, *, away=False):
        source = ipaddress.ip_address(r.remote)
        device = r.headers.get("Device-Id", "").lower()
        allowed = self.mobile_ready and str(source) == LOOPBACK if away else source in self.network
        if (
            not allowed
            or "Origin" in r.headers
            or any(
                len(r.headers.getall(k, [])) > 1 for k in ("Device-Id", "Client-Id", "Authorization")
            )
            or not device
            or not device.isascii()
            or not hmac.compare_digest(hashlib.sha256(device.encode()).hexdigest(), self.cfg["device"])
        ):
            raise web.HTTPForbidden()

    async def ota(self, r):
        self.check(r)
        raw = await r.read()
        LOG.info("ota accepted")
        url = "ws://{}:{}/xiaozhi/v1/".format(self.cfg["host"], self.cfg["port"])
        websocket = dict(url=url, version=1, token=self.token)
        if r.method == "POST":
            ssid = home_ssid(raw)
            if ssid:
                websocket["home_ssid"] = ssid
            if self.mobile_ready:
                websocket.update(
                    away_url="wss://" + self.mobile.hostname + VOICE_PATH,
                    away_token=self.mobile.token,
                )
        return web.json_response(
            dict(
                websocket=websocket,
                server_time=dict(
                    timestamp=int(time.time() * 1000),
                    timezone_offset=int(
                        (
                            __import__("datetime")
                            .datetime.now()
                            .astimezone()
                            .utcoffset()
                            .total_seconds()
                        )
                        // 60
                    ),
                ),
            ),
            headers={"Cache-Control": "no-store"},
        )

    async def voice(self, r):
        away = r.app is self.mobile_app
        self.check(r, away=away)
        token = self.mobile.token if away else self.token
        if not hmac.compare_digest(
            r.headers.get("Authorization", "").encode("utf8", "replace"), ("Bearer " + token).encode()
        ):
            raise web.HTTPForbidden()
        if self.active:
            raise web.HTTPConflict()
        self.active = True
        ws = web.WebSocketResponse(max_msg_size=32768, compress=False, heartbeat=22)
        try:
            await ws.prepare(r)
            dialog = Conversation(ws, self.agent, self.stt, self.tts, away=away)
            cameras = self.mobile_cameras if away else self.cameras
            dialog.camera = cameras.session(dialog.send, r.remote, r.headers.get("Client-Id"))
            await dialog.run()
        except Exception as exc:
            LOG.warning("stream closed error=%s", type(exc).__name__)
        finally:
            self.active = False
            with contextlib.suppress(Exception):
                await ws.close()
            LOG.info("disconnected")
        return ws


def main():
    os.umask(0o077)
    from pairing import read_config

    cfg = read_config()
    ip = ipaddress.ip_address(cfg["host"])
    if not ip.is_private or ip.is_unspecified or ip.is_loopback or len(cfg["pair"]) < 22:
        raise ValueError("invalid LAN configuration")
    handler = RotatingFileHandler(STATE / "service.log", maxBytes=250000, backupCount=2)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    LOG.handlers = [handler]
    LOG.propagate = False
    LOG.setLevel(logging.INFO)
    server = Service(cfg, ProfileAgent(STATE), mobile=load_mobile(STATE))
    LOG.info("starting")
    from voice_camera_intent import warm

    warm()
    voice = selected_voice()
    LOG.info("local speech selected speaker=%s model=%s", voice, _PRESETS[voice])
    web.run_app(server.app, host=cfg["host"], port=cfg["port"], print=None, access_log=None)


if __name__ == "__main__":
    main()
