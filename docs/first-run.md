# Your first conversation with Watcher

**English** · [Русский](first-run.ru.md) · [Home](../README.md)

Start on the computer. Leave the Watcher disconnected. The local test needs no agent account, camera, microphone or Wi-Fi password. For a real conversation you will need a working [Hermes Agent](https://github.com/NousResearch/hermes-agent) profile and a [compatible Watcher](../firmware/start.md).

## 1. Prepare the host

Choose a Mac that will remain available. On GitHub, choose **Code → Download ZIP** and unpack the archive into a permanent folder outside cloud sync. You can also use a Git checkout. Open Terminal, type `cd ` with a trailing space, drag in the folder containing `setup.sh` and press Enter. Keep the folder in place for future launches. With [Homebrew](https://brew.sh/) and the Apple command line tools available, install missing prerequisites.

```bash
brew install python@3.13 ffmpeg opus cmake
./setup.sh --plan
```

Python 3.12 also works. Git, a C++ compiler, curl and lsof are needed. On Linux, supply these programs, libopus, FFmpeg, CMake, Python and venv with your package manager. The complete wizard was exercised on macOS. Automatic login startup is macOS only.

## 2. Install locally

```bash
./setup.sh
```

Choose the language, photo time zone and an optional existing Hermes profile. Leave the profile blank to start with local audio. Type `INSTALL` to authorize the downloads. For a noninteractive local installation with downloads allowed, use `./setup.sh --install --local-only`. No system service is enabled.

The wizard creates a private environment under `~/.config/robot-watcher-hermes`, installs the Python dependencies, checks the SHA-256 digests of [Silero 5.6](https://github.com/snakers4/silero-models) and the [multilingual Whisper base model](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin), and copies fictional notes into a new workspace. If `whisper-server` is missing, it builds a CPU version from [pinned source](https://github.com/ggml-org/whisper.cpp/tree/96ec4d9823e9d0211944172da35f9f29134af990). Review upstream terms. A command-line transcriber alone cannot serve the bridge.

To select another private location, set `WATCHER_STATE` to an absolute path outside every Git checkout before setup. Keep that setting for future commands. If you have a manual pairing, keep using the [manual setup](setup.md) or choose a separate state directory. Do not start two recognizers on the same port.

New online installations include [MiniLM for camera requests](camera.md) and its Python dependencies. The two model files add about 252 MB. For an **existing wizard installation**, update the checkout, stop the bridge between conversations, run `./setup.sh --camera-intent` and restart it with your usual options. Reusing the installation or changing the profile does not download the camera model.

## 3. Check sound before pairing

```bash
./watcher doctor
./watcher self-test
```

`doctor` inventories the selected components. In local-only mode it skips Hermes and pairing. The second command starts a temporary server on loopback port 8090, generates a Russian arithmetic question using Silero, encodes and decodes real Opus, verifies the Whisper transcript, and synthesizes a fixed answer. It stops its own server. Look for `OK` at both audio stages and `SKIP` for the model and playback. To listen on the computer, use `./watcher self-test --play`. This does not test the Watcher's microphone or speaker.

## 4. Connect your own agent

Use the [Hermes setup instructions](setup.md) to configure a profile and verify that it answers a text question independently. The wizard leaves the installation of Hermes and provider sign-in to its own tools. For a profile added after the local test, run the following command.

```bash
./setup.sh --configure
```

Enter the profile name, the Hermes checkout and that installation's Python interpreter. Save with `SAVE`. An empty profile selects local-only mode. The wizard stores only settings and paths. Never enter an API key, bot token or Wi-Fi password. Use `./setup.sh --restore` to swap back to the preceding saved settings. This leaves pairing, photos, models, profiles and workspace files unchanged. Repeating plain setup keeps the existing settings.

The [optional model test](self-test.md) sends one fixed question through the Hermes client. It supports selected routes only. Read the cost and credential notes before using `./watcher self-test --with-hermes`. A passing result covers the model route. Native tools, memory and real device operation require separate checks.

The first profile you attach reserves this `WATCHER_STATE` for its own notes, photos and pairing, even after switching back to local audio. For a different profile, choose a new private directory and run setup there. To explicitly disconnect the agent from future runs, disable any login job, stop the running bridge and use `./setup.sh --install --configure --local-only`. A plain install with conflicting settings stops without changing them.

## 5. Pair and try the device

First [identify the device and check its starting firmware](../firmware/start.md). On a supported board, set `LAN_IP` to the host's stable private IPv4 address. Keep the network isolated. Run the following commands privately. Skip `pair` if the board is already paired.

```bash
./watcher pair --host "$LAN_IP"
./watcher show-url
./watcher doctor
./watcher start
```

Enter the station MAC at the hidden prompt. Transfer the private URL to **Advanced → Custom OTA URL** as described in the [device guide](../firmware/README.md). `start` runs both services in the foreground. Stop with Ctrl-C. No command above flashes the board. Use the [login guide](autostart.md) only after testing the foreground process. For a wizard installation use `./watcher login preview`, `./watcher login enable`, `./watcher login status` and `./watcher login disable`. A login job saves the configuration at enable time. Disable it before reconfiguring and re-enable after a successful foreground test.

| Check | What counts as success |
| --- | --- |
| «Ты меня слышишь?» | You see your question and hear a relevant reply. |
| Tap during the reply | Playback stops. Wait for «Слушаю» and ask a new question. |
| «Расскажи об Орбите» | With the sample workspace, the reply mentions two paper prototypes. |
| «Сделай фото» and «Что на фото?» | You see the preview. Analysis requires a vision provider and may send the photo externally. Use a non-sensitive object. |
| After a restart | Repeat the first check. For automatic startup, sign in to macOS first. |

Keep [profile tools, team requests](memory-team.md) and [private photo delivery](camera.md) disabled during the initial test. A person near the device can use the permitted capabilities.

### Optional permissions

The wizard creates a `workspace` folder inside `WATCHER_STATE` for the notes. Edit only this private copy. The `./watcher` launcher ignores provider keys and permission flags from the shell. Use the selected profile's own credential store. For the optional model test see the [diagnostic key instructions](self-test.md). The environment switches in the manual guides apply to direct Python launches.

When ready, specify only the permissions you intend **before** the command. Use `--profile-tools` for the profile's tools, `--team` for the board, `--telegram` for the verified private delivery route and `--board NAME` to select a board. For example, `./watcher --team login preview` shows the choice without applying it. Repeat your chosen flags on `start` or `login enable`. Only a login job remembers its flags. Follow the separate team and delivery prerequisites first.

## Offline installation and recovery

For offline setup, prepare Python wheels on a connected computer with the same OS, architecture and Python version. Supply a tested `whisper-server` and the Silero and Whisper files listed above. Set each variable to the local path of its file or directory. Use the interpreter that the wizard will select.

```bash
python3.13 -m pip download --only-binary=:all: -d "$WHEELS" -r bridge/requirements.txt -r bridge/requirements-voice.txt
```

On the offline host, supply the copied items.

```bash
./setup.sh --install --offline --local-only --wheelhouse "$WHEELS" --whisper-server "$SERVER" --whisper-model "$BASE_MODEL" --silero "$SILERO_MODEL"
```

For optional offline camera classification, also download the [two MiniLM files](setup.md#optional-camera-model) and these extra wheels on the connected computer.

```bash
python3.13 -m pip download --only-binary=:all: -d "$WHEELS" -r bridge/requirements-camera.txt
```

Copy the wheels and files to the offline host. Set `CAMERA_MODEL_DIR` to the folder containing both model files. On a fresh install, append `--camera-model-dir "$CAMERA_MODEL_DIR"` to the offline setup command above. For an existing wizard installation run the following instead, then restart the bridge.

```bash
./setup.sh --camera-intent --offline --camera-model-dir "$CAMERA_MODEL_DIR" --wheelhouse "$WHEELS"
```

If an installation stops, correct the missing file or dependency and retry. Keep damaged files aside privately. If port 8090 is occupied, identify the process and use the manual guide for an existing listener. The wizard will not kill it. Do not send logs, model credentials, backups or the provisioning URL to support. See [security](../SECURITY.md).
