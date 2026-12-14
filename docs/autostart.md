# Start Watcher at macOS login

**English** · [Русский](autostart.ru.md) · [Bridge setup](setup.md)

For the wizard installation, follow [first run](first-run.md). The commands below use the manual Python environment.

Login startup is optional. The job runs as the signed-in desktop user, starts immediately when enabled and starts again at login. A restart without a user signing in will leave the bridge offline. The computer must be awake with its reserved LAN address. The foreground mode also works on Linux with `lsof` and `/proc`.

## Choose who starts Whisper

Keep the checkout and its Python environments in permanent directories that macOS allows background jobs to read. Run the commands from the repository root with the same bridge Python and settings used for pairing. Use your own absolute paths in place of the examples. Supervised mode requires `lsof`.

**Managed Whisper.** Set both paths. Stop any manually started test server you own before switching to this mode. The supervisor launches one Russian whisper.cpp server on `127.0.0.1:8090` and stops its child when it exits.

```bash
export WATCHER_WHISPER_SERVER="$HOME/whisper.cpp/build/bin/whisper-server"
export WATCHER_WHISPER_MODEL="$HOME/whisper.cpp/models/ggml-small.bin"
```

**Separate Whisper.** Keep `WATCHER_WHISPER_SERVER` pointing to the trusted executable and run `unset WATCHER_WHISPER_MODEL`. Start the server separately under the same user with the same loopback binding. It needs its own startup arrangement after login. The supervisor leaves that process alone. Without an explicit server path it searches for `whisper-server` on the current PATH.

## Check before enabling

After pairing, stop any foreground bridge you started. Check the selected mode and enabled permissions. Run the supervisor in the foreground for a real voice turn, then stop it with Ctrl-C.

```bash
python bridge/watcher.py login preview
python bridge/watcher.py login run
```

The supervisor waits up to 60 seconds for the listener. Before sending each recording it checks the binding, user, process ID and executable. A failed check blocks the recording. Use trusted software and a private computer. Listener checks cannot protect against a compromised host.

## Enable and verify

Run these only if you want the job to start now and at future logins. Use your regular account without sudo.

```bash
python bridge/watcher.py login enable
python bridge/watcher.py login status
```

The job file is `~/Library/LaunchAgents/local.robot-watcher-hermes.bridge.plist`. It keeps the executable and data paths, profile, board, time zone and explicit permission switches. It omits provider credentials, the pairing URL and arbitrary shell variables. Keep credentials in the Hermes profile. The installer refuses to overwrite an existing job or start a second bridge on an occupied address.

A `loaded` status confirms registration only. Ask a question, check the captions and listen for the answer. Repeat after signing out and back in. If the service fails, review the private `service.log`, network address, server path and background access to the checkout. The job can retry after failures. Never post the plist or logs publicly.

## Disable or reconfigure

Use the same checkout and Python environment. Disable before moving files, changing permissions, switching Whisper modes or running the one-time updater.

```bash
python bridge/watcher.py login disable
python bridge/watcher.py login status
```

Expect `absent`. The pairing record, photos, models, other login items and separately managed Whisper stay in place. After changes, retest in the foreground before enabling again.

The login flow has automated tests with simulated launchd and listener responses. Confirm real login behavior on the target Mac.
