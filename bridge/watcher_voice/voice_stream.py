"""Speech boundaries and a private one-turn pipe. Only complete, visible speech is sent."""

import asyncio
import json
import re
import secrets
import logging

from voice_delivery import accept, reap_committed

_MARK = re.compile(r"(?m)^[ \t]*(?:[-–—•] |\d{1,2}[.)] )")
_HIDE = re.compile(
    r"(?is)<(?:think|reasoning|tool_call)\b[^>]*>.*?(?:</(?:think|reasoning|tool_call)>|$)|\x60{3}.*?(?:\x60{3}|$)"
)
_END = re.compile(r'[.!?…]+[»")]*?(?=\s|$)')
_SECRET = re.compile(
    r"(?i)(?:\bBearer[ \t]+\S+|(?:sk-|ghp_|github_pat_)[a-z0-9_-]{12,}|/Users/\S+|"
    r"\+?(?:\d[ ()-]?){9,}\d|<\|.*?\|>|"
    r'(?:api[ _-]?key|password|passphrase|token|secret|пароль|токен)\b[*\x60" \t]*[=:][^\r\n]*)'
)


def spoken(text):
    text = _HIDE.sub("", text)
    text = _SECRET.sub("скрыто", text)
    text = re.sub(r"!?\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
    text = _MARK.sub("", text)
    text = re.sub(r"https?://\S+|[*_#\x60]+", "", text)
    text = _SECRET.sub("скрыто", text)
    return " ".join(text.split())


def boundary(s, first, done):
    goal, limit = (12, 145) if first else (80, 225)
    for m in _END.finditer(s):
        i = m.end()
        if i > limit:
            break
        if i >= goal and (done or (i < len(s) and s[i:].strip())):
            return i
    if len(s) > limit:
        cuts = [m.end() for m in re.finditer(r"[,;:](?=\s)", s[:limit])]
        if cuts and cuts[-1] >= limit // 2:
            return cuts[-1]
        gap = s.rfind(" ", 0, limit + 1)
        if gap > 0:
            return gap
        if len(s) > 1000:
            return 1000
    return len(s) if done else 0


class Segments:
    def __init__(self, emit):
        self.emit = emit
        self.sent = ""
        self.raw = ""
        self.paused = False

    def feed(self, delta):
        if self.paused:
            return
        self.raw += delta
        if len(self.raw) > 16000 or re.search(r"<|\x60|\[|https?://", self.raw):
            self.paused = True
            return
        if not re.search(r"[\s.!?…]", delta) and len(self.raw) - len(self.sent) < 149:
            return
        self._drain(spoken(self.raw), False)

    def finish(self, text):
        self._drain(spoken(text), True)

    def _drain(self, full, done):
        if self.sent and not full.startswith(self.sent):
            # A provider can revise the tail of a stream. Never replay already spoken content.
            if not done:
                self.paused = True
                return
            tokens = list(re.finditer(r"\w+", full.casefold()))
            old = re.findall(r"\w+", self.sent.casefold())
            if old == [m[0] for m in tokens[: len(old)]]:
                full = self.sent + " " + full[tokens[len(old) - 1].end() :].lstrip(" .,?!")
            else:
                self.emit("Уточню ответ.")
                self.sent = ""
        rest = full[len(self.sent) :].strip()
        while rest:
            n = boundary(rest, not self.sent, done)
            if n <= 0:
                return
            chunk = rest[:n].strip()
            if re.search(r"\w", chunk):
                self.emit(chunk)
            self.sent = (self.sent + " " + chunk).strip()
            rest = rest[n:].strip()


class ToolStart:
    """First action of an isolated live ProfileAgent process, shared by parallel tools."""

    def __init__(self, request, reader, writer):
        import threading

        self.key = request["stream_key"]
        self.root = request["root_session_id"]
        self.reader, self.writer = reader, writer
        self.lock = threading.Lock()
        self.started = False

    def __call__(self, *_args, **_kwargs):
        import os

        with self.lock:
            if self.started:
                return
            # No arguments, results or tool names cross this pipe. Hermes swallows
            # callback exceptions, so an abandoned draft must exit *before* dispatch.
            try:
                print(
                    json.dumps(dict(tool_start=True, key=self.key, root_session_id=self.root)),
                    file=self.writer,
                    flush=True,
                )
                if self.reader.readline(64) == self.key + "\n":
                    self.started = True
                    return
            except Exception:
                pass
            os._exit(78)  # only installed in the single-request child on a closed pipe


class SpeechDraft:
    """At most one filtered clause to a private synth buffer. Never a playback event."""

    def __init__(self, request, writer):
        self.request, self.writer = request, writer
        self.done = False
        self.split = Segments(self.offer)

    def offer(self, text):
        if self.done or len(text) > 200:
            return
        self.done = True
        r = self.request
        print(
            json.dumps(
                dict(
                    prepare_speech=text,
                    key=r["stream_key"],
                    root_session_id=r["root_session_id"],
                    profile_turn=r["profile_turn"],
                ),
                ensure_ascii=False,
            ),
            file=self.writer,
            flush=True,
        )

    def __call__(self, delta):
        if self.done:
            return
        if not isinstance(delta, str) or len(self.split.raw) + len(delta) > 2000:
            self.done = True
            return
        self.split.feed(delta)


async def exchange(proc, payload, split, *, phase=None, preview=None):
    key = secrets.token_hex(16)
    gated = bool(
        phase
        and payload.get("voice_live")
        and "profile_turn" in payload
        and "watcher_photo" not in payload
    )
    ready = False
    prepare = bool(gated and preview)
    data = json.dumps(
        dict(payload, stream_key=key, voice_gate=gated, voice_prepare=prepare, voice_handoff=gated),
        ensure_ascii=False,
    ).encode()
    proc.stdin.write(data + b"\n")
    await proc.stdin.drain()
    if not gated:
        proc.stdin.close()
    final = None
    started = False
    try:
        while line := await proc.stdout.readline():
            row = json.loads(line)
            if final is not None:
                raise RuntimeError("post-final response")
            if "voice_final" in row:
                if not gated or not ready or started or split.raw:
                    raise RuntimeError("unexpected voice handoff")
                result = accept(row, key, payload, "profile_agent")
                phase("closed")
                proc.stdin.close()
                final = result
                log = logging.getLogger("watcher.direct")
                log.info("verified voice handoff")
                proc.voice_cleanup = asyncio.create_task(reap_committed(proc, log))
                return result
            if "prepare_speech" in row:
                draft = row.get("prepare_speech")
                if (
                    not prepare
                    or row.get("key") != key
                    or row.get("root_session_id") != payload["root_session_id"]
                    or row.get("profile_turn") != payload["profile_turn"]
                    or not isinstance(draft, str)
                    or not 0 < len(draft) <= 200
                    or set(row) != {"prepare_speech", "key", "root_session_id", "profile_turn"}
                ):
                    raise RuntimeError("invalid speech preview")
                prepare = False
                # No phase transition, screen, Opus or timeout change for tentative content.
                if not started and draft == spoken(draft):
                    preview(draft)
            elif "speech_delta" in row or "tool_start" in row or "voice_ready" in row:
                if (
                    row.get("key") != key
                    or row.get("root_session_id") != payload["root_session_id"]
                ):
                    raise RuntimeError("invalid speech pipe")
                if "speech_delta" in row and isinstance(row["speech_delta"], str):
                    if gated:
                        phase("closed")
                    split.feed(row["speech_delta"])
                elif gated and not started and row.get("voice_ready") is True:
                    ready = True
                    phase("ready")
                elif gated and not started and row.get("tool_start") is True:
                    for _ in range(5):
                        if not phase("onset"):
                            break
                        await asyncio.sleep(0.04)
                    started = True
                    # No yield between closing the draft window and sending the ack.
                    if preview:
                        preview(None)
                    phase("tool")
                    proc.stdin.write((key + "\n").encode("ascii"))
                    await proc.stdin.drain()
                    proc.stdin.close()
                else:
                    raise RuntimeError("invalid voice event")
            else:
                if gated:
                    phase("closed")
                    proc.stdin.close()
                final = row
                # A one-sentence answer often has no usable early boundary.
                # Start synthesis while the child exits. ProfileAgent.ask still checks the
                # full receipt, binding and exit status before releasing any bytes.
                if (
                    preview
                    and gated
                    and row.get("profile_turn") == payload["profile_turn"]
                    and row.get("root_session_id") == payload["root_session_id"]
                    and row.get("voice_route") == "native"
                    and row.get("tool_scope") == "profile_agent"
                    and row.get("zero_tools") is False
                    and isinstance(row.get("answer"), str)
                ):
                    content = spoken(row["answer"])
                    first = content[: boundary(content, True, True)].strip()
                    if 0 < len(first) <= 200:
                        preview(first)
        await proc.wait()
        if final is None:
            raise RuntimeError("missing receipt")
        return final
    finally:
        if gated and final is None:
            phase("closed")
            proc.stdin.close()
