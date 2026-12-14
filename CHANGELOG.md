# Release history

**English** · [Русский](CHANGELOG.ru.md)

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
