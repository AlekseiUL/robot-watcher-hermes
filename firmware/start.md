# Start with your Watcher

**English** · [Русский](start.ru.md) · [Home](../README.md) · [Firmware guide](README.md)

**Leave the device unchanged until you know what it runs.** You can already [test the computer](../docs/first-run.md) without connecting a board. The procedure below identifies a possible upgrade path. It never installs firmware.

## 1. Choose a starting point

| What you see | What to do |
| --- | --- |
| Seeed menus such as **Task Templates** or **Current Task** | Open **Setting → About Device** and note the model and firmware version privately. Follow the factory section below. [Seeed menu guide](https://wiki.seeedstudio.com/watcher_operation_guideline/) |
| Xiaozhi with a known version | If it is 1.8.5, check the hardware and two backups below. A version string alone cannot establish compatibility. |
| This project's 1.8.6 is already running | Skip the updater. Follow [pairing](../docs/setup.md) and test a short question, captions, interruption and camera preview. |
| A different version, a modified bootloader or an unidentified device | Keep the installed system. Get the exact hardware and boot history from the supplier before planning a change. |

### Factory Seeed or unknown layout

There is **no verified factory-to-1.8.5 conversion** in this project. The Watcher application upgrade assumes that the original Xiaozhi installation already works. A settings reset does not install Xiaozhi.

- Preserve the original system and two private full backups if the hardware and security checks below permit reads. Keep the original copies even after a future conversion. Never send them to a chat, an AI agent or an issue tracker.
- [Seeed documents](https://wiki.seeedstudio.com/build_watcher_development_environment/) a factory data region called `nvsfactory`. The [Xiaozhi board notes](https://github.com/78/xiaozhi-esp32/blob/d58d55cfe7821e61f3769c1e0eb24e7d2f56867c/main/boards/sensecap-watcher/README.md) warn that erasing it can break SenseCraft authentication. A full read includes this region.
- We inspected the public `v1.8.5_sensecap-watcher.zip` in the [upstream release](https://github.com/78/xiaozhi-esp32/releases/tag/v1.8.5). Its `merged-binary.bin` spans the factory region with erased bytes. **Do not write the merged image over a factory unit or erase the flash.** The package name alone is insufficient.
- Ask [Seeed support](https://www.seeedstudio.com/contacts) for the restore procedure for your exact model and a migration method that preserves its identity. Ask whether it can produce the [v1 32 MiB layout](https://github.com/78/xiaozhi-esp32/blob/d58d55cfe7821e61f3769c1e0eb24e7d2f56867c/partitions/v1/32m.csv) with original speech models, rollback support and a free second slot. If no supported method exists, stop here. The [return to 1.8.5](README.md#return-to-185) only undoes this project's slot switch.

## 2. Identify the board without writing flash

1. Follow the [hardware overview](https://wiki.seeedstudio.com/watcher_hardware_overview/). Use a data cable in the **bottom USB-C port**. The rear connector supplies power. Keep power stable. Avoid a long wheel press.
2. Two serial ports may appear. [Seeed's UART guide](https://wiki.seeedstudio.com/build_watcher_development_environment/) explains how to distinguish ESP32-S3 and Himax logs. Use a local serial monitor to identify the ESP32-S3. Port order varies. Avoid sharing logs and close the monitor before using esptool.
3. In a private terminal, activate ESP-IDF 5.4.1 with esptool 4.x and set `PORT` to the verified ESP32-S3 serial device. These queries can restart the board. Run them only while idle. Keep terminal output private.

```bash
python -m esptool --chip esp32s3 --port "${PORT:?Set the verified ESP32-S3 port}" flash_id
python -m esptool --chip esp32s3 --port "$PORT" get_security_info
```

**Stop** if the flash size differs from 32 MiB, secure boot or flash encryption is enabled, access is restricted, or any result is unclear. Never disable protection. Check octal PSRAM, the active slot and [bootloader rollback support](https://docs.espressif.com/projects/esp-idf/en/v5.4.1/esp32s3/api-reference/system/ota.html) separately using boot records and the original build or vendor documentation. The 1.8.6 build settings cannot establish what is already installed.

## 3. Compare two private reads

Run from the repository root on macOS or Linux. Set `PRIVATE_PARENT` to an existing absolute, non-synced directory outside the repository. Keep both files offline. [esptool reads](https://docs.espressif.com/projects/esptool/en/release-v4/esp32s3/esptool/basic-commands.html) cover the ESP flash only. The camera coprocessor and eFuses are separate.

```bash
umask 077
SAVE_DIR="$(mktemp -d "${PRIVATE_PARENT:?Choose private local storage}/watcher.XXXXXXXX")" &&
BACKUP="$SAVE_DIR/first.bin" &&
SECOND="$SAVE_DIR/second.bin" &&
python -m esptool --chip esp32s3 --port "${PORT:?Set the verified ESP32-S3 port}" --after no_reset read_flash 0 0x2000000 "$BACKUP" &&
python -m esptool --chip esp32s3 --port "$PORT" read_flash 0 0x2000000 "$SECOND" &&
python3 -B firmware/inspect_backup.py "$BACKUP" "$SECOND"
```

The first read leaves the chip in the loader to avoid an ordinary application boot between reads. If a read fails, preserve available copies, check the connection and restart the read procedure in a fresh directory. Never duplicate one file to stand in for a second hardware read.

The final command works offline with Python 3.12 or 3.13. It reads two owner-only files, compares SHA-256, screens the public partition layout, application header and digest, boot records and slot contents. It cannot prove the files came from the same device or two independent reads. It prints no paths, hashes or device identifiers.

- **STOP** means no upgrade. Different reads, an unknown layout, another application, missing models, unexpected boot records or an occupied second slot need investigation. A stop on another layout is expected. Never clear a slot to satisfy this test.
- **CANDIDATE ONLY** means continue with the [build and mandatory backup verification](README.md#upgrade-path-and-prerequisites) only if your board already runs Xiaozhi 1.8.5 in `ota_0` and all hardware checks pass. Use the fresh `BACKUP` above. Run `verify.py --backup` against your build to compare the actual partition table and speech models. Request explicit approval before any write.

The backup checker was tested using synthetic data. Factory conversion, physical recovery and a second-device installation remain unverified.
