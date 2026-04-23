# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Firmware for a BLE "buddy" device that pairs with Claude Desktop (macOS/Windows) over the Nordic UART Service. The desktop pushes session status, transcripts, and tool-permission prompts as newline-delimited JSON; the device renders them and lets the user approve/deny. Wire protocol lives in [REFERENCE.md](REFERENCE.md) and is independent of this codebase — any device that speaks Nordic UART + JSON can participate.

## Build & flash

PlatformIO with two board envs. **Specify the env** — `pio run` alone builds both.

```bash
# M5StickC Plus / Plus2 (ESP32 + AXP192)
pio run -e m5stickc-plus -t upload

# M5StickS3 (ESP32-S3 + M5PM1 PMIC, no BM8563 RTC)
pio run -e m5stack-sticks3 -t upload

pio run -e <env> -t erase                   # wipe flash first (old firmware present)
pio device monitor -b 115200                # serial logs
```

`pio run -t upload` will build **both** envs and upload only one (whichever PIO auto-detects). Always pass `-e`.

Character GIF packs (art, not code) ship separately: see `tools/prep_character.py` (converts GIFs to the on-device format) and `tools/flash_character.py` (pushes a pack over serial/BLE).

### Composing a pack from AI-generated frames

`tools/frames_to_gif.py` turns per-frame character crops into the per-state GIFs a pack expects. Typical input is a tree like `<character>/<state>/<frame>.jpg`, where each frame is a single pre-extracted character image (transparent or solid background).

```
wukong/
  sleep/      Image.jpg  Image 1.jpg  ...      (frames, any count)
  idle_1/     ...                              (idle variants — the device
  idle_2/     ...                               cycles them at runtime)
  idle_3/     ...
  busy/       ...
  attention/  ...
  celebrate/  ...
  dizzy/      ...
  heart/      ...
```

Run in batch mode (one subdir → one `<state>.gif`):

```bash
python3 tools/frames_to_gif.py wukong/ -o characters/wukong/
```

Each frame is scaled down to fit **96×110** (width is fixed by the pack format, height ≤ 235), right-aligned with 10 px to the canvas right edge, vertically centered, and flattened to a **black** background with a **64-color adaptive palette**. Default frame duration is **200 ms (5 fps)**.

Knobs: `--right-pad 10`, `--frame-ms 200`, `--width 96`, `--height 110`, `--colors 64`. Frame ordering is natural (`Image.jpg` < `Image 1.jpg` < `Image 2.jpg` < ... < `Image 10.jpg`).

Then hand-write a `characters/<name>/manifest.json` (see `characters/bufo/manifest.json` for the schema — `idle` is a list, the rest are single strings) and drag the folder onto the desktop app or flash with `tools/flash_character.py`. Pack budget is **1800 KB** total.

## Architecture

Single-threaded superloop. `M5.update()` → `dataPoll()` (drains Serial + BLE) → state derivation → sprite render → `spr.pushSprite(0, 0)`. One `M5Canvas spr(&M5.Lcd)` is the sole back buffer; all UI composes into it, then pushes once per frame.

**[src/main.cpp](src/main.cpp)** holds the loop, all UI screens (`drawHUD`, `drawInfo`, `drawPet`, `drawMenu`, `drawSettings`, `drawClock`, `drawApproval`), button dispatch, nap / auto-sleep, and the `PersonaState` / `DisplayMode` enums that gate every rendering path. It's deliberately one big file — the state machine is small enough that splitting it adds import friction without clarity.

**Rendering split** — two modes share the sprite:
- **GIF mode** — [src/character.cpp](src/character.cpp) decodes an `AnimatedGIF` frame per state (sleep/idle/busy/attention/celebrate/dizzy/heart) from LittleFS, bound at boot from `/characters/<name>/manifest.json`.
- **ASCII buddy mode** — [src/buddy.cpp](src/buddy.cpp) + 18 species in [src/buddies/](src/buddies/). Each species file exports `const Species <NAME>_SPECIES` with 7 `StateFn` frame-draw functions. The tables are gathered in `buddy.cpp` via `extern` declarations; adding a species = new file + new `extern` + table entry.
- Both render through a retargetable `static lgfx::v1::LGFXBase* _tgt` so the landscape clock face can draw direct-to-LCD without a separate code path.
- `buddyTick` is gated to ~5fps (`TICK_MS = 200`) via `lastDrawnState`/`lastDrawnSpecies`; the loop runs ~30fps. Non-tick frames re-push the unchanged sprite, so **any per-frame sprite clear outside `buddyTick` will cause flicker** (non-tick frames go blank between ticks).

**Data plane** — [src/data.h](src/data.h) is header-only and holds both the `TamaState` struct and the JSON-over-BLE/Serial ingestion (`_applyJson`). It routes transfer-protocol commands to [src/xfer.h](src/xfer.h) before treating them as state updates. **Circular include**: `data.h` includes `xfer.h` which depends on `characterInit`/`characterClose` forward-declared inside `xfer.h` — moving these out of headers without care will break the build.

**Persistence** — two namespaces:
- **LittleFS** (partition labeled `spiffs`): character packs, `/characters/<name>/*`.
- **Arduino Preferences / NVS** (partition `nvs`): pet name, owner, settings, stats, bonded BLE peer. Wrapped in [src/stats.h](src/stats.h) and inline helpers in `main.cpp`. Survives `LittleFS.format()`.

**BLE stack** — [src/ble_bridge.cpp](src/ble_bridge.cpp) wraps the Arduino ESP32 BLE library into a Nordic UART Service with a ring buffer. Advertising name is `Claude-XXXX` (last 2 BT MAC bytes) so multiple sticks in one room are distinguishable in the desktop picker. Writes are fire-and-forget — clientless writes drop silently.

**Partition layout** is `no_ota.csv` (from framework defaults) on both boards: `nvs / phy_init / factory / spiffs`. No OTA.

## Hardware matrix

| | M5StickC Plus (ESP32) | M5StickS3 (ESP32-S3) |
|---|---|---|
| PMIC | AXP192 | M5PM1 (via `m5stack/M5PM1` lib) |
| RTC | BM8563 (external I²C) | **none** — use ESP32 system clock |
| IMU | MPU6886 | different chip, **inverted Z axis** |
| Audio | piezo buzzer | ES8311 + speaker + mic |
| LED | GPIO 10 (active-low) | **no user LED** — `LED_PIN = -1` |
| Flash | 4 MB, no PSRAM | 8 MB + 8 MB OPI PSRAM |
| USB | CH9102 UART bridge | native USB-CDC (`ARDUINO_USB_MODE=1`) |

`M5.getBoard()` is the canonical runtime discriminator — branch on it rather than on `CONFIG_IDF_TARGET_ESP32S3` when behavior depends on peripherals (IMU polarity, RTC presence, VBUS sense), because both boards share the same Arduino-ESP32 variant in places.

## M5StickS3 adaptations worth knowing

The S3 port was grafted onto a codebase originally written for StickC Plus. The cross-board quirks that required special handling:

- **Sprite class is `M5Canvas`, not `TFT_eSprite`.** The original `TFT_eSprite` path (or aliasing `LGFX_Sprite` as `TFT_eSprite`) leaves the parent's SPI write transaction open on the S3's LGFX driver; subsequent `M5.Lcd.*` writes get swallowed and the panel freezes on the last pushed frame. `M5Canvas` closes the transaction correctly. If a stale splash stays on screen while serial shows the loop running, this is the reason.

- **No hardware RTC on S3.** `M5.Rtc.getTime()` returns uninitialized memory (e.g. `hours=42949`). [src/data.h](src/data.h) calls both `M5.Rtc.setTime/setDate` **and** `settimeofday()` on time sync; [src/main.cpp](src/main.cpp) `clockRefreshRtc()` reads the hardware RTC then overwrites `_clkTm`/`_clkDt` with `time(nullptr) + gmtime_r` when `M5.getBoard() == board_M5StickS3`. StickC Plus path unchanged.

- **USB power detection is board-specific.** `clockRefreshRtc()` uses `M5.Power.getVBUSVoltage() > 4000` on StickC Plus and S3; Plus2 has no VBUS sense, so it falls back to `getBatteryVoltage() > 3800`.

- **`LED_PIN` guard.** S3 sets `LED_PIN = -1`; every digitalWrite/pinMode is wrapped in `if (LED_PIN >= 0)`.

- **USB-CDC boot behavior.** `ARDUINO_USB_CDC_ON_BOOT=1 + ARDUINO_USB_MODE=1` in `platformio.ini` are required — without them the running firmware doesn't expose `/dev/cu.usbmodem*` for subsequent `pio run -t upload` auto-reset, and flashing needs manual BOOT+RST presses. When re-flashing fails with `No serial data received`, the user needs to hold BOOT, tap RST, release BOOT to enter download mode manually.

## Debugging rendering on S3

If you suspect a rendering issue, serial logs are faster than visual probes. Drop a 1 Hz `Serial.printf` from `loop()` reporting the current branch flags (`napping`, `screenOff`, `landscapeClock`, `buddyMode`, `displayMode`, `blePasskey()`) — the loop cadence should be ~30 Hz, `gate` should equal `top`, and `buddy` should equal `gate` when `buddyMode=1`. Any divergence tells you which guard is wrong before touching LCD code. **Don't rely on direct `M5.Lcd.fillRect` canaries around `spr.pushSprite` to prove "pushSprite works" — on the S3 those canaries get overwritten by pushSprite's own x=0..134 span.**
