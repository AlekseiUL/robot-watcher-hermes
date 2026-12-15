# Set up the voice bridge

**English** · [Русский](setup.ru.md)

For the wizard installation, follow [first run](first-run.md). The commands below use the manual Python environment.

Use an always-on host on the same trusted private IPv4 /24 as the Watcher. The reference host runs macOS. The Python bridge uses POSIX process groups and file permissions. Use Python 3.12 or 3.13 for the bridge and a separate environment for the speech model. The firmware build needs [its own ESP-IDF environment](../firmware/README.md).

## 1. Check the bridge without a device

From the repository root, follow the [manual setup](../README.md#manual-setup-and-developer-tests). Keep the bridge environment active for all `bridge/watcher.py` commands. Use another terminal for Whisper. Keep model downloads and all state outside the checkout.

## 2. Select a Hermes profile

Install [Hermes Agent](https://github.com/NousResearch/hermes-agent) and configure a profile that can answer a text question on its own. To start with a separate profile, use `hermes profile create watcher` and `hermes -p watcher setup`. Skip creation when using an existing profile. Keep provider settings in Hermes.

The bridge calls internal Python APIs. The reference is [Hermes revision 2e0157d](https://github.com/NousResearch/hermes-agent/tree/2e0157dd930767521e3f9ed1a7f61a7b59a0576d). Use the Python interpreter belonging to that installation. It must have the Hermes dependencies, Pillow, aiohttp, PyYAML and httpx. Paths below illustrate a source installation. Adjust them for your layout.

```bash
export WATCHER_RUNTIME="$HOME/.hermes/hermes-agent"
export WATCHER_HERMES_PYTHON="$WATCHER_RUNTIME/venv/bin/python"
export WATCHER_PROFILE=watcher
export WATCHER_STATE="$HOME/.config/robot-watcher-hermes"
export WATCHER_TIMEZONE=UTC
```

`WATCHER_HERMES_ROOT` defaults to `~/.hermes`. A named profile lives in `profiles/<name>` under this root. The bridge checks the resolved profile before accepting a voice turn. Use absolute paths. Keep these variables in the service environment across restarts.

For a new installation, start with the [fictional notes](memory-team.md). To keep them across restarts, choose a new empty directory and keep existing notes separate.

```bash
umask 077
mkdir -p "$WATCHER_STATE"
export WATCHER_WORKSPACE="$WATCHER_STATE/workspace"
mkdir "$WATCHER_WORKSPACE" && cp -R examples/workspace/. "$WATCHER_WORKSPACE/"
```

## 3. Start local speech recognition

Use the [whisper.cpp HTTP server](https://github.com/ggml-org/whisper.cpp/tree/master/examples/server) with a multilingual model. An example build on macOS follows. Use a separate working directory outside this repository. If a compatible server already runs on port 8090, reuse it.

```bash
brew install cmake
git clone --depth=1 https://github.com/ggml-org/whisper.cpp.git
cd whisper.cpp
cmake -S . -B build -DWHISPER_BUILD_SERVER=ON
cmake --build build --config Release --target whisper-server -j 4
sh models/download-ggml-model.sh small
./build/bin/whisper-server --host 127.0.0.1 --port 8090 -m models/ggml-small.bin -l ru
```

The bridge expects `POST /inference` on loopback, with a WAV file, `language=ru` and `response_format=json`. Leave this process running. A port check alone cannot validate transcription.

## 4. Install the local voice

Return to the repository root in the bridge terminal. [Silero Models](https://github.com/snakers4/silero-models) provides the Russian package separately. Review its terms before use. A Torch package contains executable code. The installer checks SHA-256 before copying and the worker checks again before loading.

```bash
python -m venv .venv-voice
export WATCHER_TTS_PYTHON="$PWD/.venv-voice/bin/python"
"$WATCHER_TTS_PYTHON" -m pip install -r bridge/requirements-voice.txt
download="$(mktemp -d)"
curl -fL https://models.silero.ai/models/tts/ru/v5_6_ru.pt -o "$download/v5_6_ru.pt"
python bridge/watcher.py install-voice "$download/v5_6_ru.pt"
```

Expected SHA-256 is `04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e`. On mismatch, stop and check the upstream version. A successful installation creates `models/v5_6_ru.pt` under the private state directory. The installer refuses to overwrite an existing package.

The default speaker is `eugene`. Write `aidar` or `eugene` as the only line in `$WATCHER_STATE/silero-voice` and reconnect to switch speakers. Both voices use the same package. On macOS the local Milena voice can provide fallback speech if installed.

### Optional camera model

For more flexible [camera requests](camera.md), download `model_optimized.onnx` and `tokenizer.json` from the pinned [multilingual MiniLM ONNX revision](https://huggingface.co/qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/tree/faf4aa4225822f3bc6376869cb1164e8e3feedd0) into a private folder outside the checkout. Set `CAMERA_MODEL_DIR` to that folder. Verify both SHA-256 digests against [the bridge constants](../bridge/watcher_voice/voice_camera_intent.py). Install in the active bridge environment only. Leave the Hermes environment unchanged.

```bash
python -m pip install -r bridge/requirements-camera.txt
mkdir -m 0700 "$WATCHER_STATE/camera-model-v1" &&
  install -m 0600 "$CAMERA_MODEL_DIR/model_optimized.onnx" "$CAMERA_MODEL_DIR/tokenizer.json" "$WATCHER_STATE/camera-model-v1/"
```

After starting the bridge, look for `camera intent ready` in its private `service.log`. With no model directory the bridge uses the original camera rules and supports timed shots. If an installed model fails validation, set the damaged directory aside privately and install verified files again.

## 5. Pair one Watcher

Reserve a stable address for the bridge host. Set `LAN_IP` to that computer's Wi-Fi or Ethernet IPv4 address. The device must be on the same /24. The host must accept incoming TCP on the chosen port from the Watcher. Pair privately using the station Wi-Fi MAC that the board sends in `Device-Id`. The router's client list can help identify it. Never paste the generated URL into a shared issue.

```bash
python bridge/watcher.py pair --host "$LAN_IP" --port 18865
python bridge/watcher.py show-url
python bridge/watcher.py doctor
python bridge/watcher.py serve
```

Enter the station MAC when prompted. The local record contains its SHA-256 fingerprint and a random pairing secret. The command refuses to replace a previous pairing. `doctor` checks dependencies, file presence, the model hash and the Whisper listener. It makes no agent, camera or Telegram request. Run `serve` in the foreground and use Ctrl-C to stop it.

Set **Advanced → Custom OTA URL** in the board's Xiaozhi Wi-Fi setup to the exact address from `show-url`, including its final slash. Use the [firmware guide](../firmware/README.md) for prerequisites, updating the inactive slot and rollback. Pairing itself does not install an application.

## 6. Confirm it works

1. Short-click the wheel and ask «Ты меня слышишь?» Check the caption and audio.
2. Ask «Что готово по проекту Орбита?» with the sample workspace selected. The project note mentions two paper prototypes.
3. Tap during a reply, wait for «Слушаю», then speak again. Test the wheel for volume.
4. Point at a non-sensitive object and say «Сделай фото». Check the preview and the new local file. Only ask for visual analysis after checking the vision provider.

## Operating modes

| Variable | Default | Effect when set to `1` |
| --- | --- | --- |
| `WATCHER_PROFILE_TOOLS` | Off | Direct native turns can use the profile's private-chat tool policy, including any allowed shell, browser and filesystem actions. |
| `WATCHER_ENABLE_TEAM` | Off | Allows the board helpers to consult configured worker profiles. Dispatch also requires the private delivery route and a roster entry with `dispatch` enabled. |
| `WATCHER_ENABLE_TELEGRAM` | Off | Allows the dedicated delivery helpers to use the verified private Telegram route. |

For all three capabilities, complete the [team setup](memory-team.md) and [delivery setup](camera.md), then launch the bridge with the following environment. First read the [security model](../SECURITY.md). The full profile can provide other ways to send data independently of the dedicated helpers.

```bash
WATCHER_PROFILE_TOOLS=1 WATCHER_ENABLE_TEAM=1 WATCHER_ENABLE_TELEGRAM=1 python bridge/watcher.py serve
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Pairing fails | Use a private terminal. Verify a host address in an RFC 1918 network, owner-only state directory, existing record and port above 1023. Stop the bridge before replacing a record. Keep any old copy private. |
| Board cannot connect | Match the exact URL, station address, /24 and firewall rules. Guest Wi-Fi may isolate clients. A mobile hotspot away from the host cannot reach its home LAN address on its own. |
| Speech works but no useful answer | Check the chosen Hermes Python and profile, provider credentials, model availability, and the compatible source revision. |
| No spoken audio | Check `doctor`, `ffmpeg`, `libopus`, the voice environment and model digest. The macOS fallback depends on the installed system voices. |
| Incorrect date in the album | Set `WATCHER_TIMEZONE` to an IANA zone before capture. The display clock uses the host's current UTC offset. |
| An agent did not reply | Check the configured team, gateway, board scope and recorded job result. A queued task cannot establish what a specialist said. |

See the rotating `service.log` in the private state directory for timing and status. Keep logs private.
