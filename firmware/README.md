# SenseCAP Watcher firmware 1.8.6

**English** · [Русский](README.ru.md)

For an already provisioned board, see the [optional mobile build 1.8.7](../docs/mobile.md). The initial installation and rollback instructions on this page apply to the LAN build only.

**New or unrecognized device?** [Start with your Watcher](start.md) to identify the original firmware, preserve two local copies and screen them offline before building.

This is the device half of [Robot Watcher + Hermes](../README.md). It runs the display, touch controller, wheel, camera and audio transport on the Watcher. The [voice bridge](../bridge/) runs on your computer.

The original 1.8.6 build was tested on a Watcher, including speech, captions, touch, wheel, camera and reboot. The public Hermes-branded build has been compiled and tested on a host. It has **not** been installed on the reference device.

| While the device is… | Short tap or wheel click |
| --- | --- |
| Idle | Start a conversation |
| Speaking | Interrupt the reply |
| Listening | End the conversation |

Turn the wheel to change volume in five-point steps. A tap triggers on release. The display shows the recognized question, a paged reply, facial expressions and camera previews. The custom panel uses Russian labels and supports Latin and Cyrillic captions. Built-in setup sounds use the upstream English profile.

**Avoid holding the wheel.** A sustained press while powered can erase settings. Use a short click for voice.

## Build without a Watcher

Use Bash, Git, tar, Python 3, a C++17 compiler and [ESP-IDF v5.4.1](https://github.com/espressif/esp-idf/tree/v5.4.1) with the ESP32-S3 toolchain. Choose a path without spaces. Initial preparation fetches [this exact Xiaozhi commit](https://github.com/78/xiaozhi-esp32/commit/d58d55cfe7821e61f3769c1e0eb24e7d2f56867c). The build downloads the [locked components](overlay/dependencies.lock).

```bash
cd firmware
. /path/to/esp-idf/export.sh
./prepare.sh
./test.sh
./build.sh
```

- `prepare.sh` extracts the pinned tree, applies [watcher.patch](watcher.patch) and copies [overlay](overlay/). Set `XIAOZHI_REPO` to a local checkout containing that commit to skip the Git download. Its working files are ignored.
- `test.sh` checks [source hashes](sources.sha256), simulates touch events and tests the backup checker with synthetic flash data. Use `SANITIZE=1 ./test.sh` for the C++ touch test with AddressSanitizer and UndefinedBehaviorSanitizer.
- `build.sh` selects `sensecap-watcher-en`, compiles and verifies the configuration, image digest, version, size and ELF match. The application is `.build/xiaozhi/build/xiaozhi.bin`. A reference build was 5,617,104 bytes. Timestamps and ELF hashes can change between builds.
- For a fresh tree, export a new absolute `WATCHER_BUILD_DIR` before running the scripts. It replaces `.build`. The prepare step refuses to overwrite an existing tree.

For a host preview, install CMake 3.20+ and the libpng development files. After the firmware build run `./test.sh --preview`. The demo renders the panel with LVGL 9.2.2 into `.build/preview/` and exercises 206 glyphs, UTF-8 wrapping, page retention and 250 synthetic turns. See [third-party materials](THIRD_PARTY.md) before distributing any binaries.

## Upgrade path and prerequisites

The tested route starts with **Xiaozhi 1.8.5** in `ota_0` on a SenseCAP Watcher ESP32-S3 with 32 MiB flash, octal PSRAM, the upstream `partitions/v1/32m.csv` layout, matching speech models and an empty `ota_1`. Both application slots are 12 MiB. A factory Seeed installation, another partition layout or a modified bootloader needs separate migration work.

**Do not run `idf.py flash`, erase flash or follow generic flashing commands printed at the end of a build.** Only the application goes into the inactive slot. Preserve the bootloader, partition table, Wi-Fi and pairing settings, camera firmware, models and original application.

1. Identify your board, flash size, bootloader rollback support, active slot and firmware from a local serial session. Stop for an unknown layout, active secure boot or flash encryption. Use stable power and keep recovery access through the lower USB port.
2. Make two independent, full 32 MiB flash reads to private storage **outside this repository**. Compare their SHA-256 digests before continuing. With ESP-IDF activated and `PORT` set to the verified serial device, the read-only command for one copy is `python -m esptool --chip esp32s3 --port "$PORT" read_flash 0 0x2000000 "$BACKUP"`. Use different unused filenames for the two reads. Backups contain credentials. Keep them offline. They exclude eFuses and the camera coprocessor.
3. After building, from `firmware/`, check the original backup using its absolute path. The checker reads files only.

```bash
(cd .build/xiaozhi && python ../../verify.py --backup "$BACKUP")
```

The checker requires a matching partition table and speech models, the original valid first boot record, an intact 1.8.5 image and an unused second slot. Stop on any mismatch. The checker cannot confirm hardware identity or bootloader behavior.

## Connect the device to your bridge

1. Start the paired voice bridge and keep it reachable on a trusted, isolated LAN. Its normal provisioning endpoint returns the WebSocket settings and time. The bridge does **not** distribute firmware. The reference transport uses plain HTTP and WebSocket. Keep the URL and pairing secret private and do not forward these ports to the internet.
2. On Xiaozhi, enter Wi-Fi setup with a short wheel click during startup before Wi-Fi connects. With no saved network reachable, setup also starts after the connection timeout. Join the temporary `Xiaozhi` access point shown on the screen and open the setup address it displays.
3. Choose **Advanced → Custom OTA URL**. Enter the private provisioning URL generated for your bridge, including the pairing segment and trailing slash. It has the form `http://<bridge-host>:<port>/xiaozhi/ota/<pair>/`. Press **Save**. This is the configuration endpoint, separate from the WebSocket and the application file.
4. Return to **Wi-Fi Config**, select the trusted 2.4 GHz network and connect. Verify the bridge accepts the board. Repeat steps 2–4 to change the endpoint. The address lives in the device's Wi-Fi settings and survives the slot update. The compiled default URL is empty.

## Install the application over OTA

The optional [single-use updater](one_update.py) is adapted from the original installation tool. It temporarily replaces the bridge on the same host and port. The public version has been tested with synthetic requests only. The regular bridge handles provisioning and voice, without offering updates.

1. Build on the bridge host. From `firmware/`, activate the same Python environment used for voice and run `python -B test_update.py` to check the protocol offline. Use a fresh, verified backup from the paired device. The checker cannot detect a stale backup if your partition contents have changed.
2. Stop the regular voice bridge. In a private terminal with the same state directory, run `python -B one_update.py --backup "$BACKUP"`. It checks the build, backup and private pairing record before binding the LAN port. Type `UPDATE` only when the board is ready. Keep a serial monitor open without automatic reset.
3. On the ready message, restart the paired Watcher once. During a 200-second window, only a matching 1.8.5 report in `ota_0` with the expected layout and ELF hash receives an extra `firmware` object containing version 1.8.6 and a temporary file URL. The file is available once to the requesting address. The updater waits for the new 1.8.6 report in `ota_1`. If it times out, inspect the current version and slots before retrying. Keep power stable.
4. Look for 1.8.6 in `ota_1` and `OTA state validated` in the serial output. The application schedules confirmation about ten seconds after WebSocket provisioning and peripheral initialization. It does not require a spoken reply. Avoid resetting during this period.
5. When the updater exits, restart the regular bridge. Reboot the Watcher once after validation. Confirm 1.8.6 still starts in `ota_1`. Test a short question, touch interruption, captions, wheel volume and an explicit photo request using a non-sensitive object. A successful boot alone cannot verify sound or camera quality.

## Return to 1.8.5

Remove any update offer first. If the new app failed to confirm, a rollback-capable bootloader may already have selected the previous slot. Check the running version and slot before writing anything.

For a manual return, connect the lower USB port. Take a fresh full flash read into a different private file, `READBACK`. Keep the original `BACKUP` unchanged. From `firmware/`, compare the current partition table and the entire original slot against that backup.

```bash
(cd .build/xiaozhi && python ../../verify.py --backup "$BACKUP" --readback "$READBACK")
```

Stop on any discrepancy. Only if 1.8.6 is still active in `ota_1` and the original `ota_0` matches, use ESP-IDF's `components/app_update/otatool.py` with the verified port and `switch_ota_partition --slot 0`. This operation changes boot selection. Restart and confirm 1.8.5, `ota_0` and a working bridge connection. A factory reset would erase settings and is unnecessary.
