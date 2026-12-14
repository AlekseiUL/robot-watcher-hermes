# Check a voice turn before pairing

**English** · [Русский](self-test.ru.md)

For the wizard installation, follow [first run](first-run.md). The commands below use the manual Python environment.

Complete the [speech setup](setup.md) through installation of Silero. Set `WATCHER_WHISPER_SERVER` to the absolute path of the trusted `whisper-server` executable, or put it on `PATH`. Install `lsof` for the listener check. Choose one mode for `127.0.0.1:8090`.

- For an existing server, leave it running and unset `WATCHER_WHISPER_MODEL`.
- To have the command start and stop its own server, set `WATCHER_WHISPER_MODEL` to the absolute model path and leave port 8090 free.

From the repository root, activate the bridge Python environment and use the same Watcher settings. Leave the device unplugged for these checks.

## Local audio

```bash
python bridge/watcher.py self-test
python bridge/watcher.py self-test --play
```

The first command runs silently. Silero speaks «Сколько будет два плюс два?» into memory. FFmpeg converts the signal and the bridge encodes and decodes real Opus packets. Local Whisper must recognize the question. The test then synthesizes the fixed answer «Четыре» with the speaker filters and checks the decoded audio. The second command also plays the answer on the computer with `afplay` on macOS or `ffplay` on Linux. It never changes the system volume.

This check uses no microphone, saved speech, photos, pairing record, provider or bot. An unavailable Silero worker fails the test even if a fallback voice exists. The local test calls only the loopback Whisper server. Neither the audio nor the transcript is sent to a model provider.

## Optional Hermes model check

Use this command only if you approve a model request. The configured provider may be remote and may charge for the request.

```bash
python bridge/watcher.py self-test --with-hermes --play
```

After Whisper recognizes the question, the bridge sends the fixed text «Сколько будет два плюс два? Ответь одним словом по-русски.» through the installed Hermes model client. It accepts only «четыре» or `4` with optional final punctuation, then speaks the canonical answer. The test uses a temporary home with no conversation history, tools, personal instructions or memory. It reads the selected profile's `model` section in `config.yaml`. The normal chat, agent permissions and gateway remain untested.

- Set `WATCHER_RUNTIME` and `WATCHER_HERMES_PYTHON` as in the [setup guide](setup.md). Use an explicit provider and model name.
- For local OpenAI-compatible servers, use `custom`, `ollama`, `lmstudio` or `llamacpp` and a base URL such as `http://127.0.0.1:9000/v1`. Only numeric loopback URLs with a port and `/v1` are accepted. No personal key is forwarded.
- For `openai`, `openrouter` or `anthropic` use the standard endpoint and supply a separate test key via `WATCHER_TEST_API_KEY` using your secret manager for that invocation. Keep it out of the repository and shell history. The diagnostic does not reuse profile keys, browser sign-ins or OAuth sessions. Unsupported settings fail the optional check. Leave off `--with-hermes` for a local-only run.

## Interpret the result

Each completed stage shows `OK` and elapsed seconds. `SKIP` means the test omitted an optional stage. A failed stage prints `FAIL` and exits with a nonzero status. Check the indicated dependency before continuing. The Silero question time includes loading the model. These timings do not predict the latency of a live conversation.

After the host checks, follow [pairing and on-device checks](setup.md). Verify the real microphone, display, sound, camera and profile separately.
