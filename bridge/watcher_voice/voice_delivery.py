"""One-turn voice worker handoff. No storage and no speculative playback."""

import asyncio
import contextlib
import json
import logging
import time

LOG = logging.getLogger("watcher.delivery")


def stored_pair(db, request, sid, answer, result):
    """Fast proof for ordinary turns. Unfamiliar history formats take the old path."""
    gate = request.get("_watcher_tool_started")
    if (
        request.get("voice_handoff") is not True
        or getattr(gate, "started", True)
        or request.get("voice_gate") is not True
        or sid != request["session_id"]
        or "watcher_photo" in request
        or result.get("completed") is False
        or any(
            result.get(k) for k in ("error", "failed", "interrupted", "partial", "user_intervened")
        )
    ):
        return False
    try:
        user, assistant = db.get_messages(sid, limit=2, latest=True)
        return (
            user["role"] == "user"
            and assistant["role"] == "assistant"
            and isinstance(user["content"], str)
            and isinstance(assistant["content"], str)
            and user["content"].strip() == request["text"].strip()
            and assistant["content"].strip() == answer.strip()
            and not assistant.get("tool_calls")
        )
    except (AttributeError, KeyError, TypeError, ValueError, NotImplementedError):
        return False


def publish(request, receipt, writer):
    # A single terminal frame, after the final text and current turn have
    # been verified. No deltas, history, or tool arguments go on this path.
    print(
        json.dumps({"voice_final": receipt, "key": request["stream_key"]}, ensure_ascii=False),
        file=writer,
        flush=True,
    )


def accept(event, key, payload, scope):
    result = event.get("voice_final")
    if (
        set(event) != {"voice_final", "key"}
        or event.get("key") != key
        or not isinstance(result, dict)
        or set(result)
        != {
            "answer",
            "session_id",
            "root_session_id",
            "profile_turn",
            "voice_route",
            "tool_scope",
            "zero_tools",
            "remember_short",
        }
        or any(result[k] != payload[k] for k in ("session_id", "root_session_id", "profile_turn"))
        or result["voice_route"] != "native"
        or result["tool_scope"] != scope
        or result["zero_tools"] is not False
        or result["remember_short"] is not False
        or not isinstance(result["answer"], str)
        or not result["answer"].strip()
    ):
        raise RuntimeError("invalid voice handoff")
    return result


async def reap_committed(proc, log):
    """Only drain the child after a terminal receipt. Never execute a turn twice."""
    started = time.monotonic()
    try:
        async with asyncio.timeout(4):
            # Nothing after the committed frame can trigger a second reply.
            unexpected = False
            while await proc.stdout.read(8192):
                unexpected = True
            code = await proc.wait()
        if unexpected or code:
            log.warning("voice cleanup after final status=%s extra=%d", code, unexpected)
        log.info("voice cleanup overlapped %.3f", time.monotonic() - started)
    except Exception as exc:
        log.warning("voice cleanup failed error=%s", type(exc).__name__)


class ImportSlot:
    """At most one unused single-use child, scoped to the open connection."""

    def __init__(self):
        self.reserved = None

    def start(self, agent):
        if self.reserved is None:
            stack = contextlib.AsyncExitStack()
            self.reserved = stack, asyncio.create_task(stack.enter_async_context(agent.preload()))

    async def take(self, stack, agent):
        if self.reserved is not None:
            holder, job = self.reserved
            self.reserved = None
            stack.push_async_callback(holder.aclose)
            try:
                proc = await job
                if proc.returncode is None:
                    return proc
            except Exception as exc:
                LOG.warning("voice preload failed error=%s", type(exc).__name__)
            await holder.aclose()
        return await stack.enter_async_context(agent.preload())

    async def close(self):
        if self.reserved is not None:
            stack, job = self.reserved
            self.reserved = None
            await asyncio.gather(job, return_exceptions=True)
            await stack.aclose()
