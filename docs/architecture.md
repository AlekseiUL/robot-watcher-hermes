# From a question to a spoken reply

**English** · [Русский](architecture.ru.md)

## One connection

1. The Watcher asks its paired LAN endpoint for time and WebSocket settings. The [service](../bridge/watcher_voice/direct_voice.py) checks the device fingerprint and subnet, then requires a bearer value for the socket. It allows one active voice connection.
2. The [firmware](../firmware/README.md) sends Opus audio and MCP capability messages. The host decodes 16 kHz mono speech, keeps a short pre-roll and measures silence.
3. A pause of roughly 300 ms can trigger early Whisper recognition. This pass cannot dispatch an action. Continued speech invalidates a draft. The bridge can begin importing Hermes while it waits for the end of a turn.
4. The [turn controller](../bridge/watcher_voice/voice_turns.py) normally waits 1.2 seconds for a complete thought or 2.5 seconds for an unfinished one. A late continuation can extend an open draft on compatible firmware. These are silence thresholds. Total response time also depends on speech recognition, the provider, tools and audio generation.
5. Screen commands use the device's MCP tools. Camera requests follow a [separate capture and selection flow](camera.md). Other requests reach the [profile dispatcher](../bridge/watcher_voice/voice_agent.py). A dedicated child process loads the profile, verifies the session and returns a result over private pipes. The host never needs to forward the user's turn through a chat bot.
6. When the route allows streaming, the [speech segmenter](../bridge/watcher_voice/voice_stream.py) waits for a useful clause or sentence. It excludes internal reasoning and tool messages. Other routes wait for evidence or the final result. A status cue during long work is separate from the answer.
7. A warm [Silero worker](../bridge/watcher_voice/warm_silero.py) renders Russian speech at 48 kHz. FFmpeg applies speaker processing and converts it to 24 kHz mono. The bridge sends Opus audio, captions and face updates to the Watcher. A short tap or wheel press can stop playback. Interrupting playback cannot undo an action already performed.

## Timing and recovery

Optional `dialog-timing.json` in the private state directory is read when a connection starts.

```json
{"normal_ms": 1200, "unfinished_ms": 2500}
```

The normal value can range from 800 to 2000 ms. The unfinished value must be at least as long and at most 4500 ms. Invalid values use defaults. Check pauses with both a short complete question and a sentence that trails off. Measure to the first meaningful spoken phrase. Provider and network delays vary.

For an ordinary voice question the bridge starts one clock when it sends the request to Hermes. The worker has 11 seconds to confirm receipt over the private pipe. The bridge verifies the turn key and session. A valid confirmation allows **30 seconds total from the original request** for the first reply fragment or tool start. Repeated confirmations and audio drafts cannot extend this time. A tool that has started uses the profile's own limits. The bridge never retries a timed-out request automatically.

Check `service.log` in the private state directory for `stage=startup` if the worker failed to confirm receipt or `stage=reply` if it confirmed and then missed the reply deadline. Camera requests have separate timeouts.

## Agent boundaries

- The default route can consult the profile, history available to it and the selected [workspace](memory-team.md). Deterministic handlers manage the screen, photos and explicitly enabled handoffs.
- With `WATCHER_PROFILE_TOOLS=1`, general requests use native Hermes tools resolved from the profile's Telegram policy. This is the policy key used by Hermes. The transport is still the local voice connection. Simple greetings and photo work keep their dedicated paths.
- Session IDs belong to the voice channel. An existing chat's entire transcript is never copied into this repository. The agent may read relevant history if the profile allows it.
- A handoff receipt, the stored team directory and a worker's answer represent different states. A pending or ambiguous dispatch must not be executed a second time by the general agent.

## Reference and portable defaults

The reference setup used a continuously running Mac, a private Hermes profile, shared project memory and a team board. This edition keeps those integration points. The project index reads local Markdown instead of depending on a private search service. The sample roster has two fictional roles. The device and spoken prompts use the name Hermes. Personal identities, service definitions tied to a host, private endpoints and model files are excluded.
