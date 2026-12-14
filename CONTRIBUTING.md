# Contributing

**English** · [Русский](CONTRIBUTING.ru.md)

Please isolate firmware changes from bridge changes where practical. Describe the user-visible behavior and include a synthetic regression test.

- Follow the [manual setup](README.md#manual-setup-and-developer-tests) and run `./scripts/test.sh`. For native Kanban schema coverage install `bridge/requirements-test.txt` and set `WATCHER_RUNTIME` to the [compatible source](docs/setup.md). Tests use temporary homes.
- Run `python scripts/check_docs.py` and `python firmware/test_update.py` with the bridge environment active.
- For firmware work use `./firmware/test.sh` with a fresh build directory. Follow the [build guide](firmware/README.md) for ESP-IDF and the optional LVGL preview. Keep the source checksum manifest and notices consistent with intentional changes.
- Distinguish loopback tests, simulator renders and on-device checks in your report. Use fictional dialogues and generated images. Keep credentials, session exports, device logs, build trees, models and backups outside the repository.

Read [SECURITY.md](SECURITY.md) before attaching diagnostics. The project uses the [MIT license](LICENSE) for original contributions. Preserve upstream notices and font licenses.
