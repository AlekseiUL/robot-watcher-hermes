# Watcher camera and photo album

**English** · [Русский](camera.ru.md)

A capture takes one JPEG. In the normal Hermes profile session, the bridge saves it on the host before answering. You can then ask several questions about the same picture, return to it by date, or request delivery to a verified private chat.

## Try a conversation

The speech rules in this build use Russian. Start with a printed test card that contains no personal information.

| Say | What happens |
| --- | --- |
| «Гермес, сделай фотку» | Take one photo and save it locally. |
| «Гермес, через три секунды сделай фото и скажи, что перед тобой» | Wait for the timer, save one shot and describe that image. |
| «Какого он цвета?» | Use the selected image again. You can move the object away before asking to check that no new photo is taken. |
| «Что я держу в руке?» | A request to see what you are holding can take a new shot without the word «фото». |
| «Прочитай текст на фото» | Ask the configured Hermes vision model to read the selected picture. |
| «Переведи на английский» | Continue working with the same frame while it is in focus. |
| «Сколько фото ты сделал вчера?» | Count saved photos locally. |
| «Какие фотографии ты сделал вчера?» | Count them and request visual descriptions of up to the three newest matches. |
| «Опиши вторую фотографию за вчера» | Open the second image in chronological order for that day. |
| «Пришли мне последнее фото в Телеграм» | Request delivery of the newest saved image if Telegram is enabled. |
| «Забудь снимок» | Clear the conversation selection. The file stays in the album. |

A request to look through the camera can also create a new photo. Say «Опиши последнее фото» to use an existing shot. When a time or date matches multiple images, give a number. The bridge keeps the list in capture order, even when only three descriptions are read aloud. A failed capture blocks automatic reuse of an older shot.

## Camera requests and timing

New online installations include MiniLM. If you used the wizard before this update, run `./setup.sh --camera-intent` from the updated checkout and restart the bridge. See [offline instructions](first-run.md#offline-installation-and-recovery) or [manual setup](setup.md#optional-camera-model) for other installations.

MiniLM runs locally and interprets the whole Russian request. With a picture selected, «Что ты видишь?» asks about that picture. Say «Посмотри на меня» to take a fresh shot instead. Speech recognition and classification can make mistakes. The classifier cannot authorize a Telegram delivery or a team request.

- Ask for a single shot with a delay of **1 to 30 seconds**, using a whole number. The bridge counts from the estimated end of speech in automatic mode or from the end of recording in manual mode. It still waits for a complete request. The default pause of about 1.2 seconds can delay a one-second shot.
- Starting to speak again in automatic mode, interrupting the turn or disconnecting cancels a pending timer. The bridge skips a shot if it misses the deadline by more than 0.45 seconds. An immediate request older than five seconds also expires.
- Timing refers to the command sent to the Watcher. The sensor and network can add a delay before you see the preview.

## Local storage and privacy

- The album lives in `photos/` under `WATCHER_STATE`. The default is `~/.config/robot-watcher-hermes/photos/`. The bridge creates the directory with mode `0700` and writes the original JPEGs with mode `0600`. Keep the state directory outside the checkout and any shared or synced folders.
- Set `WATCHER_TIMEZONE` to an IANA time zone before the first capture. The default is `UTC`. Filenames store the local capture time and a truncated SHA-256 digest. Changing the zone later does not rewrite old timestamps.
- The in-memory frame expires after 90 seconds. A selected album file can be reopened and verified after that. Disconnecting clears the conversation selection. There is no automatic file expiry. Delete unwanted JPEGs on the host and manage any exported copies separately.
- Capture and counting work locally. For visual descriptions, reading text and image-based follow-ups, the bridge passes the original JPEG and the question to the Hermes vision provider. Follow-ups can include the previous exchange about that frame. A remote provider receives this material even if Telegram and team dispatch are disabled.
- Pairing identifies a device. Anyone within microphone range may issue a command. Keep the device on a trusted network and avoid pointing it at private documents or bystanders.

## Transport

The bridge discovers `self.camera.take_photo` over the paired Xiaozhi MCP connection. A capture opens one pending upload at `/xiaozhi/vision/v1/`. The receiver checks the connected peer, device identity, bearer token and per-request challenge. It accepts one decodable JPEG up to 512 KiB. The longest side is limited to 2048 pixels and the total area to 2048 × 1536 pixels.

The upload uses plain HTTP on the local network. These checks cannot encrypt the image or the credential in transit. Do not expose the service to the public internet. A phone hotspot alone does not provide a route back to the host.

## Optional delivery

These settings control the dedicated photo actions. Configure any broader Hermes profile tools separately.

**Telegram.** Set `WATCHER_ENABLE_TELEGRAM=1` only after configuring the profile's bot and private chat. The bridge needs `TELEGRAM_BOT_TOKEN`, matching single-user values for `TELEGRAM_HOME_CHANNEL` and `TELEGRAM_ALLOWED_USERS`, a connected Hermes gateway and an existing verified private notification subscription on `WATCHER_BOARD`. The gateway must handle both Kanban dispatch and notifications. Keep credentials in the private runtime environment.

The bridge re-encodes a copy to remove EXIF and other metadata. Visible details remain in the pixels. It checks the Telegram receipt against the expected bot, private chat and returned photo. If confirmation is lost, check the chat before requesting another send. Replaying the same request cannot automatically send a second copy. A new spoken send command counts as a new request.

**Composition review.** With the same verified reply route, enable `WATCHER_ENABLE_TEAM=1` and add the `reviewer` profile to the local `team.json` roster with `dispatch` set to `true` and to the Kanban `dispatch_profiles` list. Prepare the private `agents/reviewer/requests/` directory under `WATCHER_WORKSPACE` and grant the reviewer access. Say «Покажи рецензенту и спроси его мнение» with a shot selected. The bridge stages a task, writes a cleaned copy in `requests/Watcher/` under the task ID, and verifies the reply subscription before promoting the task. The card contains instructions. The JPEG remains in the recipient's inbox and may be processed by the reviewer's own provider.

## Offline checks

From the repository root, use the bridge Python environment with Pillow and aiohttp installed.

```sh
cd bridge/watcher_voice
python -m unittest test_voice_album test_voice_camera test_voice_camera_phrases \
  test_voice_gallery test_voice_photo_actions test_voice_photo_dates \
  test_voice_photo_delivery test_photo_followup test_voice_vision_followup
```

To test the classifier with real model files, also run `python -m unittest test_camera_intent` in the same folder with the camera packages installed and `WATCHER_STATE` pointing to the directory that contains `camera-model-v1/`.

These checks use temporary albums, generated pixels, fake gateway responses and mocked camera uploads. They do not verify physical optics, the live vision provider or delivery to a real chat.
