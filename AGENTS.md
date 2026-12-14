# Robot (Watcher) + Hermes

## Help someone install their Watcher

Follow the owner's language. Work from the repository root. Read [first run](docs/first-run.md), [device identification](firmware/start.md) and [privacy](SECURITY.md). Russian versions are linked below. Keep host setup, a working agent and a verified device as three distinct milestones.

1. Identify the host, its operating system, Python 3.12/3.13 and available dependencies. Ask which computer will stay on. Use `./setup.sh --plan`. Tell the user about package downloads and the installation location. Leave existing environments, services, profiles, credentials and the board untouched.
2. Use `./setup.sh` for a new private installation. For an agent-driven first run with download permission, use `./setup.sh --install --local-only`. Use the manual guide for an existing installation. Never place state, credentials, photos, backups or recordings under Git. Never request passwords, access tokens, account exports or a provisioning URL in chat.
3. Run `./watcher doctor` and `./watcher self-test`. Report each OK, SKIP and failure. Ask before playback or a provider call. A local test uses a fixed answer and cannot establish microphone, agent or hardware readiness. Resolve failures before continuing.
4. Let the owner select a configured Hermes profile. Use `./setup.sh --configure` to change settings deliberately. Keep profile tools, team dispatch, Telegram, login startup and external tests off unless requested. Never import real team data for a demo.
5. Determine the board and active firmware. For factory Seeed, unknown flash layout, incompatible backups, an occupied second slot or uncertain rollback, stop device changes. There is no verified factory migration here. Never erase flash, write a merged image, reset credentials or run a generic full flash. A backup candidate alone cannot authorize a write.
6. Pair only on a trusted private network. The owner enters the station MAC and transfers the URL in their own terminal. For an explicitly authorized update, follow the slot, backup and recovery checks in [firmware](firmware/README.md). Never read or upload backup contents or disclose secret output.
7. Verify a real question, both captions, interruption, a non-sensitive camera test and the sample project. Check again after a restart if authorized. Report remaining uncertainties. If no second device was tested, say so.

## Настройка с помощью агента

Прочитайте [первые шаги](docs/first-run.ru.md), [проверку устройства](firmware/start.ru.md) и [правила приватности](SECURITY.ru.md). Начните с компьютера, который останется включённым. Покажите план через `./setup.sh --plan`. С разрешения владельца установите компоненты в отдельную папку. Сначала проверьте звук без подключения устройства. Не включайте платные запросы, инструменты полного профиля, Telegram, команду или автозапуск без поручения.

Для заводской Seeed и неизвестной разметки остановитесь до записи. Привязку с секретным адресом выполняет владелец в своём терминале. Не запрашивайте секреты и резервные копии в чате. Изменения прошивки требуют отдельного поручения, подтверждённой совместимости и двух совпадающих копий. Выводите результаты по этапам. Чётко различайте локальный тест, ответ модели и проверку физического устройства.

## Development checks

Use only synthetic inputs in tests. Run `python3 scripts/test_setup.py`, `python3 scripts/check_docs.py`, `./scripts/test.sh` and the relevant firmware checks from [CONTRIBUTING.md](CONTRIBUTING.md). Keep both language editions and their executable examples in sync. Inspect the exact staged diff and scan for credentials before publishing. Never commit generated setup files, machine-specific paths, flash content, raw diagnostics or model files.
