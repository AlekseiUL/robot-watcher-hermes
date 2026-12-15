# Watcher on a phone hotspot

**English** · [Русский](mobile.ru.md) · [Home](../README.md)

**1.8.6 remains the default for home use.** The optional 1.8.7 source is for experienced owners with a working, paired 1.8.6 Watcher, a saved phone hotspot with a distinct network name and an existing Cloudflare Tunnel. The computer running Hermes and the tunnel must stay online. The repository provides a build and tests only. There is no 1.8.7 installer.

## Decide who can see the data

Read [privacy and permissions](../SECURITY.md) first. Cloudflare terminates TLS and can see voice, photos, captions, device identifiers and bearer tokens. Anyone nearby can use the profile's permissions. Start with limited tools. Home provisioning sends credentials over plaintext HTTP. Use an isolated, trusted LAN and keep the provisioning service off the Internet. A Wi-Fi name alone cannot authenticate a network.

## Configure the host

1. Stop the bridge between conversations. In a private shell, export `WATCHER_STATE` to the existing owner-only directory containing `pairing.json`, outside Git. Replace `voice.example.org` with a dedicated lowercase hostname you control, without a scheme, port or path. This creates `mobile.json` once with mode `0600` and a separate random token of 64 lowercase hexadecimal characters. Never print, share or reuse it.

```bash
python3 - <<'PY'
import json, os, secrets
from pathlib import Path

state = Path(os.environ["WATCHER_STATE"])
hostname = "voice.example.org"
if hostname.endswith(".example.org") or not (state / "pairing.json").is_file():
    raise SystemExit("Check hostname and WATCHER_STATE")
fd = os.open(state / "mobile.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as out:
    json.dump(dict(hostname=hostname, token=secrets.token_hex(32), port=18866), out)
PY
```

2. For a [dashboard-managed tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/), add a published application on the bridge computer’s tunnel. Set a dedicated hostname, path `^/xiaozhi/(vision/)?v1/$` and service `http://127.0.0.1:18866`. Check that DNS points to the tunnel and unmatched paths return 404. Keep the original `Host` header and enable WebSockets.

For a locally managed tunnel, point the dedicated hostname at the tunnel in DNS. Then add these [tunnel rules](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/configuration-file/) to the existing `ingress` list before wildcard rules and the final catch-all. Replace both hostnames. Preserve the original `Host` header and allow WebSockets. Keep the LAN port, pairing and updates private.

```yaml
- hostname: voice.example.org
  path: ^/xiaozhi/(vision/)?v1/$
  service: http://127.0.0.1:18866
- hostname: voice.example.org
  service: http_status:404
```

3. Apply the tunnel configuration and restart the [bridge](setup.md) with its usual options. Verify that port `18866` listens only on loopback, other paths return 404 and anonymous voice and photo requests fail. Invalid settings or a busy port leave the bridge in LAN-only mode.

## Prepare the board and build separately

**Boot 1.8.6 on the trusted home LAN first.** Its normal provisioning request must cache `websocket.home_ssid`, `away_url` and `away_token` on the board. Verify this privately before any upgrade. A successful local call alone cannot prove it. Without `home_ssid`, 1.8.7 skips provisioning and cannot open either route.

From the repository root, activate [ESP-IDF 5.4.1](../firmware/README.md) and use a fresh build directory. Preparation and compilation may download dependencies.

```bash
export WATCHER_BUILD_DIR="$(mktemp -d)"
./firmware/prepare-mobile.sh
SANITIZE=1 ./firmware/test-mobile.sh
./firmware/build-mobile.sh
```

These checks simulate route selection and audio playback. They do not test a physical device. Keep two matching [independent backups](../firmware/start.md) and a verified recovery plan. **Stop if the target slot is occupied or rollback is uncertain.** Never clear a slot, use the 1.8.6 updater for this build or follow generic flash commands.

## Test and switch off

On an independently verified 1.8.7 installation, start at home. Check a spoken answer, both captions and the last words of a long reply. Close the conversation, switch to the hotspot and open a new session. A network change can drop an active session. After a cold start, wait for SNTP time synchronization before retrying TLS. Test a non-sensitive photo, then repeat at home.

To disable remote access, remove the tunnel route, move `mobile.json` into private storage and restart the bridge. Boot 1.8.7 at home to clear its cached mobile credentials. Verify local speech and failed remote access. For a firmware rollback, use only the recovery procedure verified for your board.
