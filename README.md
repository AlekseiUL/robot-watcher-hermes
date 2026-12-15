# Robot (Watcher) + Hermes

**English** · [Русский](README.ru.md) · [First run](#first-run) · [Manual setup](#manual-setup-and-developer-tests) · [Hardware](firmware/README.md) · [Voice setup](docs/setup.md) · [Privacy](SECURITY.md) · [Useful links](#useful-links)

![Robot (Watcher) + Hermes](docs/assets/hero.svg)

**Talk to your [Hermes Agent](https://github.com/NousResearch/hermes-agent) through a SenseCAP Watcher.** Press the wheel, ask a question and see both sides of the conversation on the round screen. Ask for a photo, then ask a second question about the same image.

[![Firmware 1.8.6](https://img.shields.io/badge/firmware-1.8.6-097f77)](firmware/README.md)
[![ESP-IDF 5.4.1](https://img.shields.io/badge/ESP--IDF-5.4.1-234867)](firmware/build.sh)
[![Bridge checks](https://img.shields.io/badge/bridge-offline%20tests-31639a)](.github/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/license-MIT-35715e)](LICENSE)

<p align="center">
  <img src="docs/assets/listen.png" width="23%" alt="Listening">
  <img src="docs/assets/question.png" width="23%" alt="Recognized question">
  <img src="docs/assets/answer.png" width="23%" alt="Paged spoken reply">
  <img src="docs/assets/photo.png" width="23%" alt="Photo state">
</p>

*LVGL renders from the firmware with fictional dialogue. The voice interface and captions are in Russian.*

## First run

[Install the computer side](docs/first-run.md) · [Check your board](firmware/start.md) · [Test speech](docs/self-test.md) · [Start at login](docs/autostart.md)

On a prepared Mac, run `./setup.sh` from this folder. Leave the profile blank to try local speech without an account. Run `./watcher self-test` to verify actual audio before pairing. It does not listen to your microphone. The wizard does not flash the device, install Hermes itself or turn on remote tools.

**Factory Seeed owners should start with [device identification](firmware/start.md).** The firmware upgrade requires a compatible Xiaozhi 1.8.5 layout. A verified conversion from a factory system is still unavailable.

For help from an AI agent, open this repository in Codex or Hermes and ask it to follow [AGENTS.md](AGENTS.md). Start with host checks only.

## What you can do

| Say this to the Watcher | What happens |
| --- | --- |
| «Что готово по проекту Орбита?» | Hermes reads the current project note. The [example workspace](examples/workspace/) contains a small exhibition project. |
| «Гермес, через три секунды сделай фото и скажи, что перед тобой» | The [local camera model](docs/camera.md) interprets the request. Hermes uses one image for the description and follow-up questions. |
| «Сделай фотку» → «Прочитай текст» → «Переведи на английский» | The [camera and album](docs/camera.md) keep track of the selected frame across turns. |
| «Сколько фотографий было вчера?» | The bridge counts local photos using the configured time zone. |
| «Отправь последнюю фотографию мне в Телеграм» | Optional private delivery uses a verified recipient and checks the Telegram receipt. |
| «Спроси у исследователя, какие есть источники» | With [team dispatch](docs/memory-team.md) enabled, Hermes can ask a specialist and check for a reply. |
| «Подмигни» | The face responds on the device. |

You can speak for **up to five minutes** in one turn, with a limit of **12,000 transcript characters**. Whisper transcribes longer questions locally in parts. Hermes receives the complete question once you finish. The bridge [allows longer pauses](docs/architecture.md#timing-and-recovery) as you speak. For photos, ask for a shot and then for delivery in separate short requests.

A short tap or wheel click starts a conversation, interrupts a spoken reply or closes listening, depending on the current state. Turn the wheel for volume. Wait for **Слушаю** before speaking after an interruption. Hands-free interruption during playback is unavailable. A long press on the wheel can reset device settings.

## Manual setup and developer tests

If you used the wizard, continue with [first run](docs/first-run.md). The steps below are an alternative installation. Avoid duplicate pairing and speech servers.

Start with an offline check on a Mac with Python 3.12 or 3.13. Run these commands from the repository root. For Python 3.12, use `python3.12` when creating the environment. On Ubuntu, install `libopus0` and `ffmpeg` with your package manager and skip the Homebrew command.

```bash
brew install opus ffmpeg
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r bridge/requirements.txt
./scripts/test.sh
```

The tests include a loopback Watcher, real Opus packets, simulated speech and model replies, synthetic photos and temporary storage. No board, account, model download or API key is required. Native Kanban schema tests need the compatible Hermes checkout. The macOS speech fallback check requires the local Milena voice.

1. [Set up the bridge](docs/setup.md) on an always-on computer. Connect an existing Hermes profile, Whisper and Silero. Pair one Watcher on a trusted LAN.
2. [Build the firmware and check the original installation](firmware/README.md). The documented upgrade starts from Xiaozhi 1.8.5 with a verified 32 MiB layout and a free second slot. Make two private flash backups before installing anything.
3. [Try the sample project](docs/memory-team.md). Enable profile tools, team handoffs and Telegram delivery individually when appropriate.

**Already using 1.8.6 at home?** The [optional mobile build](docs/mobile.md) adds a secure WebSocket connection through a tunnel when Watcher joins a saved hotspot. It buffers audio only away from home. The standard installer still builds 1.8.6 for the LAN.

## How it fits together

```text
Watcher  ⇄  LAN bridge  →  local Whisper  →  selected Hermes profile
   ↑             │                                  │
   └── captions and Opus audio ← local Silero ←─────┘
                 └── photo album · vision · workspace · optional team
```

The ESP32-S3 handles touch, audio, camera and the LVGL screen. The computer runs speech recognition, the agent and speech synthesis. The bridge calls the Hermes profile directly. Telegram is optional for conversation. [Follow a turn through the system](docs/architecture.md).

**Use a trusted network.** The bridge uses HTTP and WebSocket on a private IPv4 /24. Anyone near the device can speak to it. Local speech processing still allows Hermes to send text and images to its configured providers. Review [data flows and permissions](SECURITY.md) first.

## Scope and verification

The reference build ran on hardware. This distribution replaces account-specific integrations with configurable paths and a fictional workspace. Its Hermes-branded 1.8.6 application was built with ESP-IDF and tested with the host display and touch harnesses. It has not been flashed to the reference board. See the [release notes](CHANGELOG.md) for the validation boundaries.

## Useful links

- [YouTube](https://youtube.com/@alekseiulianov) · Video walkthroughs of AI projects and tools.
- [Sprut AI on Telegram](https://t.me/Sprut_AI) · Experiments, news and project updates.
- [Community chat](https://t.me/+eH-qNIDmud8zNDZi) · Ask questions and compare setups.
- [AI Операционка](https://t.me/tribute/app?startapp=sJyg) · Practical guides, project breakdowns and working files.

[Contributing](CONTRIBUTING.md) · [MIT license for original work](LICENSE) · [Third-party firmware materials](firmware/THIRD_PARTY.md)

Independent community project. Hardware, Hermes, Xiaozhi, Whisper and Silero belong to their respective maintainers.
