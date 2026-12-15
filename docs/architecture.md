# From a question to a spoken reply

**English** · [Русский](architecture.ru.md)

## One connection

1. The Watcher asks its paired LAN endpoint for time and WebSocket settings. The [service](../bridge/watcher_voice/direct_voice.py) checks the device fingerprint and subnet, then requires a bearer value for the socket. It allows one active voice connection.
2. The [firmware](../firmware/README.md) sends Opus audio and MCP capability messages. The host decodes 16 kHz mono speech, keeps a short pre-roll and measures silence.
3. Local Whisper [transcribes long turns in parts](../bridge/watcher_voice/voice_long.py). The screen shows the latest words. A pause of roughly 300 ms can trigger a preliminary pass on a short question. The bridge can load Hermes while you speak. Individual transcript fragments cannot trigger actions.
4. The [turn controller](../bridge/watcher_voice/voice_turns.py) allows longer pauses as the question grows. On compatible firmware you can continue speaking while the draft is still open. The bridge combines the transcript before dispatch.
5. Screen commands use the device's MCP tools. Camera requests follow a [separate capture and selection flow](camera.md). Other requests reach the [profile dispatcher](../bridge/watcher_voice/voice_agent.py). A dedicated child process loads the profile, verifies the session and returns a result over private pipes. The host never needs to forward the user's turn through a chat bot.
6. When the route allows streaming, the [speech segmenter](../bridge/watcher_voice/voice_stream.py) waits for a useful clause or sentence. It excludes internal reasoning and tool messages. Other routes wait for evidence or the final result. A status cue during long work is separate from the answer.
7. A warm [Silero worker](../bridge/watcher_voice/warm_silero.py) renders Russian speech at 48 kHz. FFmpeg applies speaker processing and converts it to 24 kHz mono. The bridge sends Opus audio, captions and face updates to the Watcher. A short tap or wheel press can stop playback. Interrupting playback cannot undo an action already performed.

In automatic mode, the first audio packet can trigger an import of Hermes modules for the next question. The new process reads no chat history and runs no tools before the question arrives. Disconnecting the Watcher closes any unused process.

For a full-profile answer without tools, the [delivery code](../bridge/watcher_voice/voice_delivery.py) compares the question and final answer with the last two messages in the same session. A match allows the verified reply to play while the worker exits. The bridge never plays the draft. Photos, tools and unsupported history formats keep the usual checks. Model time still contributes to the delay.

## Timing and recovery

In automatic mode, the bridge uses these default silence thresholds to decide when you have finished speaking.

| Time spent speaking | Complete thought | Unfinished thought |
| --- | ---: | ---: |
| Under about 10 seconds | 1.2 s | 2.5 s |
| About 10 to 30 seconds | 2.5 s | 3.5 s |
| About 30 seconds and up | 3.0 s | 4.0 s |

For long questions, the limits are **five minutes of audio** and **12,000 transcript characters**. If the bridge detects a missing segment or the request exceeds either limit, it will reject the request. Repeat it in shorter parts.

The selected Hermes profile receives the complete long question, including corrections at the end. The profile and [tool settings](setup.md#operating-modes) determine which tools it can use. For [camera tasks](camera.md), make separate short requests to take and send a photo.

Optional `dialog-timing.json` in the private state directory is read when a connection starts.

```json
{"normal_ms": 1200, "unfinished_ms": 2500}
```

The normal value can range from 800 to 2000 ms. The unfinished value must be at least as long and at most 4500 ms. Invalid values use defaults. Check pauses with both a short complete question and a sentence that trails off. Measure to the first meaningful spoken phrase. Provider and network delays vary.

For an ordinary voice question the bridge starts one clock when it sends the request to Hermes. The worker has 11 seconds to confirm receipt over the private pipe. The bridge verifies the turn key and session. A valid confirmation allows **30 seconds total from the original request** for the first reply fragment or tool start. Repeated confirmations and audio drafts cannot extend this time. A tool that has started uses the profile's own limits. The bridge never retries a timed-out request automatically.

Check `service.log` in the private state directory for `stage=startup` if the worker failed to confirm receipt or `stage=reply` if it confirmed and then missed the reply deadline. Camera requests have separate timeouts.

## Playback and interruption

On Watcher 1.8.6 in automatic mode, the bridge ignores an `abort` with `reason=wake_word_detected` during playback. This keeps a false wake detection from cutting off the reply. To interrupt, briefly tap the screen or click the wheel, then wait for **Слушаю**.

The bridge paces Opus packets and adjusts the estimated end of playback if sending stalls. The device sends no acknowledgement when sound reaches the speaker. To verify a long reply, listen for the last words before **Слушаю** appears. The log records when the bridge sends audio.

## Agent boundaries

- The default route can consult the profile, history available to it and the selected [workspace](memory-team.md). Deterministic handlers manage the screen, photos and explicitly enabled handoffs.
- With `WATCHER_PROFILE_TOOLS=1`, general requests use native Hermes tools resolved from the profile's Telegram policy. This is the policy key used by Hermes. The transport is still the local voice connection. Simple greetings and photo work keep their dedicated paths.
- Session IDs belong to the voice channel. An existing chat's entire transcript is never copied into this repository. The agent may read relevant history if the profile allows it.
- A handoff receipt, the stored team directory and a worker's answer represent different states. A pending or ambiguous dispatch must not be executed a second time by the general agent.

## Reference and portable defaults

The reference setup used a continuously running Mac, a private Hermes profile, shared project memory and a team board. This edition keeps those integration points. The project index reads local Markdown instead of depending on a private search service. The sample roster has two fictional roles. The device and spoken prompts use the name Hermes. Personal identities, service definitions tied to a host, private endpoints and model files are excluded.
