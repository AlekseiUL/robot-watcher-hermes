"""One synthetic turn before pairing. No microphone, profile session or captured text."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from time import monotonic

QUESTION = "Сколько будет два плюс два?"
ANSWER = "Четыре."
_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "anthropic": "https://api.anthropic.com",
}


def add_arguments(parser):
    parser.allow_abbrev = False
    parser.add_argument(
        "--with-hermes",
        action="store_true",
        help="Send the fixed arithmetic question through the Hermes model client. May incur costs.",
    )
    parser.add_argument("--play", action="store_true", help="Play the answer on this computer.")


def _route(api_key):
    """Extract only the selected model route. Deny implicit, alternate and OAuth routes."""
    import yaml
    from watcher_config import PROFILE_HOME

    config = PROFILE_HOME / "config.yaml"
    if config.is_symlink() or not config.is_file() or config.stat().st_size > 2_000_000:
        raise ValueError
    model = yaml.safe_load(config.read_text(encoding="utf-8"))["model"]
    provider = model["provider"].strip().lower()
    name = model.get("default") or model.get("model")
    base = (model.get("base_url") or "").strip().rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,199}", name):
        raise ValueError
    if provider in ("custom", "ollama", "lmstudio", "llamacpp"):
        if not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\]):[0-9]{1,5}/v1", base):
            raise ValueError
        return "custom", name, base, "no-key-required"
    if provider not in _ENDPOINTS or (base and base != _ENDPOINTS[provider]) or not api_key:
        raise ValueError
    return provider, name, _ENDPOINTS[provider], api_key


def _model_worker():
    """Run in a fresh home. Never invoke AIAgent, load chat history or register tools."""
    runtime, provider, model, endpoint, key = json.load(sys.stdin)
    if provider == "custom":
        from urllib.parse import urlsplit

        address = urlsplit(endpoint)
        if address.hostname not in ("127.0.0.1", "::1") or not address.port:
            return 1

        # Guard redirects and incidental client lookups in this disposable process.
        def loopback(event, args):
            if event == "socket.getaddrinfo" and args[0] != address.hostname:
                raise PermissionError
            if event == "socket.connect" and args[1][:2] != (address.hostname, address.port):
                raise PermissionError

        sys.addaudithook(loopback)

    sys.path.insert(0, runtime)
    from agent.auxiliary_client import resolve_provider_client

    client, selected = resolve_provider_client(
        provider=provider, model=model, explicit_base_url=endpoint, explicit_api_key=key
    )
    if not client or selected != model:
        return 1
    try:
        result = client.chat.completions.create(
            model=selected,
            messages=[{"role": "user", "content": QUESTION + " Ответь одним словом по-русски."}],
            timeout=20,
        )
        reply = result.choices[0].message
        if getattr(reply, "tool_calls", None) or getattr(reply, "function_call", None):
            return 1
        # A successful exit represents exactly one canonical reply. Nothing else crosses back.
        return 0 if re.fullmatch(r"(?:четыре|4)[.!]?", reply.content.strip().casefold()) else 1
    finally:
        if hasattr(client, "close"):
            client.close()


def _ask_hermes(home, route, python):
    from watcher_config import RUNTIME

    if not (RUNTIME / "agent/auxiliary_client.py").is_file():
        raise ValueError
    child = subprocess.run(
        [python, "-I", "-B", str(Path(__file__).resolve()), "--model-worker"],
        input=json.dumps([str(RUNTIME), *route]).encode(),
        env={
            "HOME": str(home),
            "HERMES_HOME": str(home / ".hermes"),
            "PATH": os.defpath,
            "TMPDIR": str(home),
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_CACHE_HOME": str(home / "cache"),
        },
        cwd=home,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=40,
        check=True,
        umask=0o077,
    )
    if child.stdout != ANSWER.encode("utf-8"):
        raise ValueError
    return child.stdout.decode("utf-8")


def _roundtrip(pcm):
    from voice_audio import Decoder, encode_frames

    if not 4800 <= len(pcm) <= 480000 or len(pcm) % 2:
        raise ValueError
    packets = encode_frames(pcm, rate=24000, frame_ms=60)
    with contextlib.closing(Decoder()) as decoder:
        decoded = b"".join(decoder.decode(packet) for packet in packets)
    # The Watcher decoder in the bridge returns 16 kHz mono regardless of encoder rate.
    if not packets or len(decoded) != 1920 * len(packets):
        raise ValueError
    samples = memoryview(decoded).cast("h")
    if max(samples) - min(samples) < 500:
        raise ValueError
    return decoded


def _verify_transcript(text):
    phrase = re.sub(r"\s+", " ", text.strip().casefold())
    if not re.fullmatch(r"сколько будет (?:два|2) *(?:плюс|\+) *(?:два|2)[.?!]?", phrase):
        raise ValueError


async def _play(home, pcm):
    from voice_speech import _wav, _command

    wav = _wav(pcm)
    if sys.platform == "darwin":
        path = home / "answer.wav"
        path.write_bytes(wav)
        await _command(["/usr/bin/afplay", str(path)], b"")
    elif shutil.which("ffplay"):
        await _command(["ffplay", "-nodisp", "-autoexit", "-i", "pipe:0"], wav)
    else:
        raise RuntimeError


@contextlib.contextmanager
def _stage(label, advice):
    start = monotonic()
    try:
        yield
    except Exception:
        print(f"FAIL  {label}  {advice}")
        raise
    print(f"OK    {label}  {monotonic() - start:.2f}s", flush=True)


async def _test(args, home, key, python):
    from voice_speech import WarmSilero, _speaker_audio, _convert, transcribe

    async with contextlib.AsyncExitStack() as resources:
        with _stage("Silero / question", "Check the installed voice, checksum and voice Python."):
            worker = await resources.enter_async_context(WarmSilero())
            question = await worker.render(QUESTION)
        with _stage("FFmpeg / Opus input", "Check ffmpeg and libopus."):
            async with asyncio.timeout(10):
                prompt = _roundtrip(await _convert(question, "wav"))
        with _stage("Whisper", "Check the local Russian model on port 8090 and retry."):
            _verify_transcript(await transcribe(prompt))
        if args.with_hermes:
            with _stage("Hermes route", "Check the profile and docs/self-test.md."):
                route = _route(key)
            with _stage("Hermes model", "Check the Hermes environment, provider and answer."):
                answer = await asyncio.to_thread(_ask_hermes, home, route, python)
        else:
            answer = ANSWER
            print("SKIP  Hermes model  Using a fixed local answer.")
        with _stage("Silero / answer", "Check the voice worker."):
            wav = await worker.render(answer)
        with _stage("FFmpeg / Opus output", "Check the audio filters and libopus."):
            async with asyncio.timeout(10):
                reply = _roundtrip(await _speaker_audio(wav, "wav", worker.voice))
        if args.play:
            with _stage("Playback", "Check afplay on macOS or ffplay elsewhere."):
                async with asyncio.timeout(10):
                    await _play(home, reply)
        else:
            print("SKIP  Playback  Use --play for an audible check.")


def run(args) -> int:
    """Run from the standalone CLI, with the normal profile and pairing code bypassed."""
    from watcher_config import STATE

    if args.with_hermes and os.environ.get("WATCHER_LOCAL_ONLY") == "1":
        print("No Hermes profile. Use ./setup.sh --configure.", file=sys.stderr)
        return 1

    # The optional diagnostic key must not reach any audio process or subprocess arguments.
    original = os.environ.copy()
    try:
        with tempfile.TemporaryDirectory(prefix="watcher-preflight-") as tmp:
            os.environ.clear()
            os.environ.update(HOME=tmp, TMPDIR=tmp, WATCHER_STATE=str(STATE))
            for setting in (
                "PATH",
                "LANG",
                "WATCHER_ASR_PID",
                "WATCHER_ASR_EXE",
                "WATCHER_TTS_PYTHON",
            ):
                if setting in original:
                    os.environ[setting] = original[setting]
            asyncio.run(
                _test(
                    args,
                    Path(tmp),
                    original.get("WATCHER_TEST_API_KEY") if args.with_hermes else None,
                    original.get("WATCHER_HERMES_PYTHON") or sys.executable,
                )
            )
    except Exception:
        print("Self-test incomplete. See docs/self-test.md or docs/self-test.ru.md.")
        return 1
    finally:
        os.environ.clear()
        os.environ.update(original)
    print("Host self-test passed for the selected stages. Device not tested.")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] != ["--model-worker"]:
        raise SystemExit(2)
    if _model_worker() != 0:
        raise SystemExit(1)
    sys.stdout.buffer.write(ANSWER.encode("utf-8"))
