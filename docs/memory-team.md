# Memory and team requests

**English** · [Русский](memory-team.ru.md)

The bridge reads a small local workspace on each relevant turn. It also supports a Hermes Kanban board for questions, assignments and verified replies. You can use the notes without a board or Telegram. The sample entries are fictional and all workers start with dispatch disabled.

The [wizard](first-run.md) already creates a private `workspace` with examples. Skip the copy step and select permissions through `./watcher`.

## Try the sample

From the repository root, copy the [example workspace](../examples/workspace/) to a new private directory. Use the same absolute `WATCHER_WORKSPACE` in the service environment.

```sh
export WATCHER_WORKSPACE="$(mktemp -d)"
cp -R examples/workspace/. "$WATCHER_WORKSPACE/"
```

Use a permanent directory outside the repository for actual notes. Keep the workspace small and grant access only to the intended account. Anyone within hearing distance may hear the answer. The device verifies a session and the active Hermes profile, but it cannot identify the speaker.

| Source | Purpose | Try saying |
| --- | --- | --- |
| `memory/*.md` | Shared keyword search | «Как перевозить стенд?» |
| `projects/<id>/README.md` | Shared project title and current summary | «Что готово по проекту Орбита?» |
| `projects/<id>/*.md` | Related details and decisions | «Какие решения по проекту Орбита?» |
| `owner/profile.md` and `owner/*.md` | Personal preferences and notes | «Что ты знаешь обо мне?» |
| `owner/mission.md` | A short direct answer from the first body line | «Какая моя миссия?» |
| `owner/projects/<id>/README.md` | Additional projects for the trusted profile | «Что в проекте Эскиз?» |
| `team.json` | Role descriptions and spoken names | «Кто в команде?» |

Use unique lowercase ASCII project IDs with digits, hyphens or underscores, starting with a letter or digit. The first `#` heading gives a project its spoken name. The reader matches a title or ID as a whole phrase. It recognizes common singular forms of single Russian nouns in topic questions, including «Расскажи об Орбите». For irregular names put up to 16 literal variants in `projects/<id>/aliases.json`, for example `["Путь звезды", "Пути звезды"]`. Keep the array under 4096 bytes. A request matching multiple shared projects requires clarification before assignment. It can use the last named shared project for a follow-up. A verified result means the bridge read the original file. The maintainer is responsible for keeping the contents accurate.

Notes are UTF-8 Markdown, at most 64 KiB each. The reader considers up to 64 visible entries per directory, skips symlinks and hidden files, and returns short excerpts. Put the main facts near the top. Keyword matching is local and literal. This portable layout replaces the deployment's private index and project registry. It needs no indexing server.

Only use notes suitable for the voice channel. Some credential-like lines are filtered, but the filter cannot catch every secret. The selected model provider may process the excerpts. Optional full-profile mode (`WATCHER_PROFILE_TOOLS=1`) also exposes the permissions of the installed Hermes profile. Use a dedicated profile if it should have limited access. The switches below govern the bridge's own handlers.

## Add workers

The keys in [team.json](../examples/workspace/team.json) must match real Hermes profile IDs. Each entry has a spoken `label`, short `role`, optional list of `aliases` and a boolean `dispatch`. List Russian case forms as separate aliases. Duplicate keys, conflicting aliases and malformed entries disable the roster. Creating a roster does not provision Hermes profiles.

1. Prepare the Hermes profiles, gateway and a shared Kanban board. Set `WATCHER_BOARD` to its slug. The default is `watcher-team`. Use the [compatible Hermes source](https://github.com/NousResearch/hermes-agent/tree/2e0157dd930767521e3f9ed1a7f61a7b59a0576d) with scoped notifications and run events.
2. Set `dispatch` to `true` only for intended workers in the private copy. Include their IDs under `kanban.dispatch_profiles` in the existing `WATCHER_HERMES_ROOT/config.yaml`. Enable `WATCHER_ENABLE_TEAM=1` for scoped board reads. The voice profile cannot assign itself work through this route.
3. For handoffs also enable `WATCHER_ENABLE_TELEGRAM=1`. Set `kanban.dispatch_in_gateway` and `kanban.notify_in_gateway` to `true`. The gateway must have a fresh heartbeat in the Hermes root, list the selected profile in its served profiles and report a connected Telegram adapter for that profile. Set `TELEGRAM_HOME_CHANNEL` and `TELEGRAM_ALLOWED_USERS` to the same single positive private user ID. Leave `TELEGRAM_HOME_CHANNEL_THREAD_ID` unset.
4. Establish a private notification subscription on that board through the Hermes gateway first. Verify that its platform is `telegram`, the chat type is `dm`, the notifier is the selected profile, both IDs match the configured user, and the delivery mode is `notify+wake`. An absent or mismatched route prevents dispatch. A running bot alone is insufficient.

For example, merge these keys into the existing Kanban settings if both sample workers are available.

```yaml
kanban:
  dispatch_in_gateway: true
  notify_in_gateway: true
  dispatch_profiles:
    - researcher
    - reviewer
```

With the Telegram switch enabled, the trusted profile can also retrieve topical snippets from the configured private dialogue via the Hermes persistence reader. This requires the verified gateway and single-user settings. Group chats, other users and tool logs are excluded.

## Ask and follow up

- «Спроси у исследователя, какой план выбрать для проекта?»
- «Поручи исследователю подготовить план выставки».
- «Что ответил исследователь?»

The bridge accepts a literal, single-recipient work request. Past messages cannot create a new task. A new card starts blocked and is promoted only after the private return route is verified. An existing matching card is never promoted or claimed by a new conversation. If a receipt is uncertain, inspect the board before repeating the request.

The bridge checks the card, assignee, run, ordered claim/spawn/completion events and subscription before reading a short answer. During an active conversation it can announce the verified answer once within 30 minutes. Explicit follow-ups can replay it in the same conversation. The private receipt file retains up to 32 entries with identifiers, fingerprints, timestamps and playback state. Kanban itself stores the assignment and result. See [camera actions](camera.md) for the optional reviewer inbox.

## Offline checks

From `bridge/watcher_voice`, run the following in the bridge's Python environment.

```sh
PYTHONPATH=.:.. python -B -m unittest test_voice_memory test_voice_consult test_voice_queue
```

Memory and consultation tests use fictional data and temporary files. The optional native-schema suite uses an in-memory database and blocks network access and subprocesses. It skips when `WATCHER_RUNTIME` lacks the required Hermes modules.
