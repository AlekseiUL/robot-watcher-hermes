# Security and privacy

**English** · [Русский](SECURITY.ru.md)

Use a trusted private LAN and a dedicated, least-privileged Hermes profile first. Keep the bridge, state and model environments under your control.

- **Anyone who can speak to the Watcher can use the configured permissions.** Pairing checks a device and session. It cannot identify a human speaker. A nearby person can hear replies and read captions.
- On the home LAN, HTTP provisioning, camera uploads and WebSocket traffic use plaintext. Device identifiers can be imitated. A leaked pairing URL or captured traffic can compromise the session. Keep the device on an isolated network. Avoid port forwarding, public proxies and untrusted hotspots.
- [Optional mobile mode](docs/mobile.md) uses WSS and HTTPS. The tunnel provider terminates TLS and can see voice, images and credentials. Publish only the two documented paths to the dedicated loopback listener. Keep `mobile.json` private and never expose the LAN port. A device check cannot identify the speaker.
- The profile's model and vision providers may receive text, images and excerpts from the workspace. Local Whisper and Silero only cover speech processing. Configure providers according to the sensitivity of your data.
- Asking what the Watcher can see can trigger a [photo and visual analysis](docs/camera.md) even without the word «фото». The local classifier can misinterpret speech. Keep private material out of view.
- Native profile tools can include terminal, browser, file writes, messaging and third-party services. The dedicated Telegram and team flags gate their specific handlers. They cannot constrain other tools already available to a full profile. Use a restricted account and workspace if other people can approach the device.
- Treat transcripts, text read from pictures, files and external tool output as untrusted. Filtering and prompt rules cannot guarantee secret removal. Keep credentials out of spoken content and notes.
- Private state includes `pairing.json`, a session pointer, service logs and potentially photos, handoff receipts and local voice assets. Hermes keeps its own sessions and memory. Photos can outlive the connection. Manage retention separately in each location.
- Model packages can execute code. Use trusted sources, keep checksum verification enabled and verify build inputs. Full flash backups may contain network credentials and device identity. Keep backups offline and outside Git.

## If something leaks

Stop the bridge and the optional updater. Rotate any exposed credentials at their source. For a leaked pairing URL, move the old record into protected storage, pair again and replace the board's URL. Review diagnostics, external actions, connected profiles and retained data before restarting.

Use GitHub private vulnerability reporting if available. Never post a working pairing URL, address, account, flash image, voice recording, personal photo, token or raw log in an issue.
