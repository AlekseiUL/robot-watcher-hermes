# Release history

**English** · [Русский](CHANGELOG.ru.md)

## Unreleased

### Optional 1.8.7 build

- [Mobile mode](docs/mobile.md) adds a separate, opt-in loopback listener for voice and requested snapshots. Pairing and firmware updates stay on the LAN.
- Watcher selects the route for each new conversation. Away from home it can queue 5–8 Opus packets to absorb jitter. The initial hold ends within 360 ms of the first packet.
- A reference device booted 1.8.7 and passed home voice and camera checks. A software client tested the external connection. The public build has not been flashed to hardware. The standard installer still targets 1.8.6.

### Voice bridge

- If the answer arrives while you are still speaking, the bridge skips the pending progress announcement.
- The bridge can load Hermes modules for the next question during playback. A tool-free reply can play before the worker exits once the question and final answer match the saved session.
- In automatic mode on Watcher 1.8.6, a wake word detected during playback no longer cuts off a reply. A tap or wheel click still stops it. The bridge adjusts audio timing after a stall.
- [Longer questions](docs/architecture.md#timing-and-recovery) now allow up to five minutes and 12,000 transcript characters, up from 45 seconds and 1,800 characters. Local Whisper transcribes in parts. The bridge waits longer during pauses and rejects incomplete or oversized requests.
- The bridge [checks worker readiness](docs/architecture.md#timing-and-recovery) separately from waiting for a reply. An acknowledged request can now finish after the old 11-second cutoff.
- Ask in Russian for [one photo, a timed shot or a description](docs/camera.md). Follow-up questions can use the same saved image. The local classifier cannot authorize sharing a picture.
- New online installations include the camera model. For an existing wizard installation, update the source, run `./setup.sh --camera-intent` and restart the bridge. See [first run](docs/first-run.md) for offline installation.

## 1.8.6-host.1

The Watcher firmware stays at 1.8.6. This source release updates the host and setup tools.

- Try [local speech](docs/first-run.md) before pairing. Connect a configured Hermes profile separately and opt into [macOS login startup](docs/autostart.md) if desired.
- Keep each profile's notes, pairing and photos in its own state directory. Enable optional permissions explicitly for each launch.
- Ask about a project using common Russian case forms or aliases. Ambiguous requests require clarification before dispatch.
- [Identify the board](firmware/start.md) and screen two private backups before considering an upgrade. A factory conversion is still unverified.

On macOS, the host test used real Silero, Opus and Whisper with a synthetic question. An isolated Hermes client used a loopback model stub. No fresh device, production account or real login job was used to validate this release.

## 1.8.6

First source distribution of Robot (Watcher) + Hermes. The version follows the Watcher application.

- Watcher-specific Xiaozhi overlay, animated face, touch and wheel controls, Cyrillic captions, camera preview and a second-slot installation path.
- Python LAN bridge with Opus, early Whisper recognition, pause handling, streamed speech segments and local Silero 5.6. Eugene is the default Russian speaker.
- Direct Hermes profile access, separate voice session, Markdown project memory, optional team requests and private photo delivery.
- Local photo album, date selection and follow-up questions about the selected frame.

### Validation

Two application builds completed with ESP-IDF 5.4.1. Host checks exercised 206 caption glyphs, 250 simulated turns, touch handling, backup validation and a simulated single-use update. The bridge tests used a disposable environment, synthetic photos, loopback networking and a temporary Hermes database. A separate macOS check rendered three phrases with the checksum-verified Eugene package.

The earlier reference build was used on a physical Watcher. This source distribution was tested on the host. Its installation, speaker sound, external provider responses and real message delivery still require verification in the recipient's own setup.

### Distribution

Build from the pinned upstream revision using the [firmware guide](firmware/README.md). The release contains source, tests, documentation and generated display examples. Firmware binaries, flash dumps, private state, service credentials and model weights are excluded. See [third-party materials](firmware/THIRD_PARTY.md).
