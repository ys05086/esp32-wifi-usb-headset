# ESP32 Wi-Fi USB Headset

**English** | [한국어](README.ko.md)

**A Wi-Fi ↔ USB audio bridge.** An ESP32-S3 board plugs into any device that supports USB audio as a USB headset, and lets you **hear that device on your computer over Wi-Fi**. In the other direction, your computer's microphone becomes that device's microphone.

It works with anything that recognizes a USB headset, such as a phone, a tablet or another PC. Listen to what the device plays (video, games, music, calls) on the headphones of the computer you are already using, without a cable, and talk to the device through your computer's microphone. Move the board between devices, or keep one board per device, to listen to several devices from one computer in turn.

```text
PC microphone → ESP32 Audio Bridge → Wi-Fi → ESP32 → USB microphone → device
PC headphones ← ESP32 Audio Bridge ← Wi-Fi ← ESP32 ← USB speaker    ← device
```

- [`firmware/`](firmware/): ESP32-S3 firmware. A USB Audio Class 2 headset plus Wi-Fi UDP audio.
- Repository root: the Windows app **ESP32 Audio Bridge**, which connects your computer's microphone and headphones to the board, and **ESP32 Board Setup**, which installs the firmware and sets up the board over its COM cable.
- [PROTOCOL.md](PROTOCOL.md): the UDP format the board speaks. Any other program can send and receive it too.

| ESP32 Audio Bridge | ESP32 Board Setup |
|---|---|
| ![Connected mixer showing the microphone waveform and a peak of −6 dBFS](docs/images/audio-bridge-en.png) | ![ESP32 Board Setup after reading a board](docs/images/board-setup-en.png) |

Screenshots show the Windows UI with synthetic microphone levels and sample devices, addresses, Wi-Fi credentials and counters. No live hardware was used for these captures. [Dark mode](docs/images/audio-bridge-dark-en.png) · [Korean screenshots](README.ko.md)

> **⚠️ This is an experimental project.** Wi-Fi and USB packet problems can still make the sound drop out, crackle or degrade now and then. How often depends on the device and the network. Do not rely on it yet for important calls, streams or recordings.

The Windows programs support **English and 한국어**. Choose a language at the top right of Audio Bridge; it changes immediately without interrupting audio and is saved for the next launch. The first launch follows the Windows locale (Korean for a Korean locale, English otherwise). Audio quality dialogs, connection details and board setup opened from the app use the selected language. Reopen an already open board setup window to apply a new language. Device names stay as reported by Windows. Both the [firmware installation guide](FIRMWARE_INSTALL.md) and the steps below use the English UI labels.

## Windows app update · 2026-12-27

If your board already runs duplex firmware, **update the PC app only**. The wire format stays at 48 kHz PCM16 and the default playback buffer stays at 80 ms. Extract the new build into a separate folder and copy your previous `settings.json` into it to keep your devices and preferences.

- The [live microphone waveform](https://github.com/ys05086/esp32-wifi-usb-headset/commit/2d57de17b774e9e300837da302e379ed18663422) in **Volume** shows your input level as you speak. [Check your gain](#microphone-volume) if **Clipping** appears.
- [Playback and sending](https://github.com/ys05086/esp32-wifi-usb-headset/commit/2014a6e46221d93b80289e0f87ed5c246fb367d9) now follow packet deadlines more closely. The player no longer declares the next packet missing one block early during normal playback. The microphone sender uses a high-resolution clock and spaces out packets after a short stall.
- [Device selection and themes](https://github.com/ys05086/esp32-wifi-usb-headset/commit/f7327392a000f0c0c2306bac2802d9fe41b0b1c0) persist across launches. If your saved headphones are missing, the app asks you to choose an output. Switch to [dark mode](docs/images/audio-bridge-dark-en.png) at the top right.
- The app limits NumPy's OpenBLAS workers to [reduce committed memory at startup](https://github.com/ys05086/esp32-wifi-usb-headset/commit/a80c588ee8c6153208bcf2070dcfc619d9f784e6). Recording and playback keep their own threads.

[Choosing a buffer](#playback-buffer-and-diagnostics) · [Before and after](#buffer-test-results) · [Windows builds](https://github.com/ys05086/esp32-wifi-usb-headset/actions/workflows/windows.yml)

## What you need

- An **ESP32-S3-N16R8** board (16 MB flash). It was tested on a board with separate **COM** (flashing and logs) and **USB/OTG** (audio) ports.
- Two USB data cables: COM ↔ computer for flashing, USB ↔ the device you want to hear.
- A Windows computer and a 2.4 GHz Wi-Fi router. The computer can be on the same router by cable or 5 GHz.

## How to use

1. **Get the PC programs:** download the `ESP32-Audio-Bridge-Windows` ZIP from a successful [ESP32 Audio Bridge Windows Actions run](https://github.com/ys05086/esp32-wifi-usb-headset/actions/workflows/windows.yml) and unzip it. It holds `ESP32AudioBridge.exe` (listen and talk), `ESP32BoardSetup.exe` (board setup and firmware) and the firmware itself. Keep the `_internal` and `setup_files` folders next to them; Python is not needed. Open Audio Bridge and select **English** at the top right if necessary.
2. To install the firmware, connect the board's **COM** port to the computer and run `ESP32BoardSetup.exe` (also under **Board setup…** in the app). Check the selected port, open the **Firmware** tab and press **Install firmware**. For updates, leave **Reset settings too** unchecked to keep your settings. To flash by hand with esptool instead, see the [firmware install guide](FIRMWARE_INSTALL.md).
3. Open **Wi-Fi · USB**. Under **Router Wi-Fi (2.4 GHz)**, enter your router's name and password and press **Save**. Once the board joins, press **Copy address**. Without a router, connect directly to **Board Wi-Fi** (`ESP32-Headset-XXXX`) and use `192.168.4.1`. Use **Show password** or **Copy** to get the board's randomly generated password. You can also save your own password or generate a new one.
4. **Plug into the device:** connect the board's **USB** port to the device you want to hear. A USB audio device named **`ESP32 Wi-Fi Headset`** appears on it. Phones usually switch to it on their own; on a Windows PC, pick the USB headset speaker and microphone endpoints (their names depend on Windows and the USB driver) in the sound settings.
5. In Audio Bridge, paste the board's IPv4 address into **ESP32 address**. Under **Audio routing**, choose a microphone, audio interface or virtual cable for **Microphone input** and your headphones for **Headphone output**. Press **Connect** at the bottom and check for **Connected** at the top.
6. **Listen:** the device's sound now plays on your computer's headphones, and your computer's microphone reaches the device's microphone. To switch devices, move the board or connect to another board's address.

If sound works in only one direction or not at all, open **Wi-Fi · USB** in Board Setup, change **USB mode**, save, then unplug **both** the board's USB and COM cables and plug them back in. What worked in testing (your devices may differ):

| Device the board is plugged into | Setting that worked |
|---|---|
| Windows PC | Standard |
| iPhone | Adaptive (with Standard, only the microphone direction worked) |
| Galaxy | Apple |
| iPhone | Apple (worked fine, but may have issues) |

**Good to know**

- Listen on **headphones**. With speakers, the device's sound reaches your computer's microphone and goes back to the device. Never route the device's sound back into the microphone or a virtual cable.
- The board buffer (about 60–100 ms), USB buffer (about 30 ms), PC playback buffer (40/80/120 ms) and Wi-Fi conditions all contribute to latency. **PC queue** at the bottom shows only the amount of audio waiting for playback on the PC.
- One board takes one program at a time. Stop the connection before switching programs.
- Each board makes its own Wi-Fi password on first boot; only the setup program (over the COM cable) shows it. Settings change only over that cable or from the board's own Wi-Fi; from the router side the board's page shows status only.
- Audio travels as unencrypted UDP, and any device on the same router can send to the board. Use it on a network you trust.
- If you hear dropouts, open **Diagnostics** and press **Save diagnostics**.

The code and documentation written for this repository are under the [MIT License](LICENSE) (the firmware: [firmware/LICENSE](firmware/LICENSE)). Third-party software and its notices keep their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), `licenses/` and [LICENSING.md](LICENSING.md). The review of the full binary distribution terms is still in progress.

## ESP32 Audio Bridge in detail

Under **Audio routing**, each list shows the device name and driver API (WASAPI, MME, DirectSound, WDM-KS, etc.). Numbers distinguish duplicate names. WASAPI devices appear first. Virtual cables available only through other APIs are also selectable.

- Choose **Dark mode** or **Light mode** at the top right to switch themes during a session. The app remembers your choice and applies it to newly opened quality and board setup windows. [Dark mode preview](docs/images/audio-bridge-dark-en.png)
- Input and output choices are saved immediately, even if you quit before connecting. On first launch, choose **Headphone output** if multiple outputs are available.
- If you see **Check settings**, follow the guidance at the bottom. A missing or ambiguous output leaves the field blank. Plug it in, press **Refresh devices** or `F5` and check both selections. Outputs with identical names and drivers require confirmation after restarting.
- **Delayed response** appears after a connected board stops replying for more than two seconds. The status recovers when replies resume. After eight seconds without a reply, the session ends. If you see **Connection failed**, open **Diagnostics** for the error, follow the guidance at the bottom and press **Reconnect**.
- The app checks the PC device list again before connecting. Two consecutive failed activity checks on the same stream end the session and identify the affected input or output. Reconnect the device, refresh the list and confirm your selections. A driver that still reports an active stream can mask silence.
- **Volume** and **Diagnostics** remain available while connected. Press **Disconnect** before changing the address, devices, playback buffer or audio quality. In narrow windows the tabs move below the devices. With a tab in focus, use the left and right arrow keys to switch tabs.

### Playback buffer and diagnostics

Disconnect, open **Latency & quality → Playback buffer**, choose a value and reconnect. Change one setting at a time to compare delay and dropouts.

| Playback buffer | When to use it |
|---|---|
| **80 ms** | Start here with Original PCM. This is the default. |
| **40 ms** | Try a shorter delay if the Missed and Underruns counters stay steady. |
| **120 ms** | Try this if device audio cuts out and Underruns keeps increasing. Expect more delay. |

This setting affects only audio coming from the device to the PC. The app accepts reordered packets until their playback deadline and corrects for differences between the device and PC clocks. After more than 300 ms without valid return packets, it clears the old audio and refills the buffer.

At the bottom, **Received** counts packets accepted by the PC, **Missed** counts packets skipped at their playback deadline and **Underruns** counts how often the PC ran short of playback data. **Board underruns** in **Diagnostics** concerns the microphone path in the other direction.

**Diagnostics** distinguishes microphone queue overflow, stale audio, queue trimming and blocked UDP sends. The sender spaces out packets after a short scheduling delay. A longer stall or a persistently full queue can cause the app to drop blocks to limit accumulated delay. You may hear a gap. Missing return packets play as silence.

Once you start a session, **Save diagnostics** in **Diagnostics** saves a JSON report with device names, board address, sample rates, packet arrival gaps, reordering, underruns, device errors and board counters. It records no audio. The last session's counters remain available after disconnection until you start another session. Zero errors do not guarantee clean USB audio on the board.

<details>
<summary>View the Diagnostics tab with sample devices and counters</summary>

![Connection details with PC audio errors and send and receive counters](docs/images/audio-diagnostics-en.png)

</details>

### Volume and USB mode

Under **Volume**, adjust or **Mute** the **Microphone** and **Device audio** channels independently. With a slider in focus, use the arrow keys for small adjustments and `Home` or `End` for the minimum or maximum.

With firmware that supports it, **Device audio** is linked with the phone's volume. Pressing the iPhone's volume buttons moves the slider, and moving the slider sets the board's level. The most recent adjustment takes effect. The board applies the level, from silence at the left end of the slider to 0 dB at the right. The phone's own volume display does not follow a change made on the PC. A phone that scales the stream itself (some Android phones) keeps its own volume, and the slider adjusts on top of it. With older firmware the slider turns the sound down on the PC only. It is separate from the Windows volume.

Below the address the app shows the board's **current USB mode**, read about every 3 seconds; a saved setting only shows after the board restarts. The query runs on its own thread, apart from the audio. If the board does not answer, the mode shows as unknown, and the diagnostics JSON keeps the last query time and the board's USB transfer counters.
Standard is the Windows-compatible profile and Apple the Apple-compatible one; neither is limited to that operating system. Adaptive is an experimental profile without speaker feedback. Keep whatever already works. USB compatibility concerns the device on the USB side, not the computer on the Wi-Fi side.

The address and device names are saved in `settings.json` next to the executable. Start the app after the audio devices are connected.
The two-way firmware is required; the older microphone-only firmware does not answer this app.
Audio is 48 kHz PCM16, mono in each network direction.
The app checks each audio device's supported formats. Devices without 48 kHz (some capture cards) open at their default rate (e.g. 96 kHz) and go through a streaming resampler, which adds filter delay and an input buffer. Check **Diagnostics** for the actual input and output rates.

## Microphone volume

Connect, open **Volume** and speak at your usual volume. The bars above the **Microphone** slider grow in place with your voice and settle into a dotted line during silence.

- **dB** beside the percentage shows the gain you chose. **dBFS** beside the waveform shows the recent peak after that gain. Peaks closer to 0 dBFS leave less headroom.
- If **Clipping** appears, lower the microphone slider and try the loudest part again. The meter measures the PC input before resampling and AAC. It cannot confirm what reached the USB device.
- Muting the microphone or leaving **Volume** pauses the meter. The display keeps only recent peak values and adds no audio buffer.

<details>
<summary>See the microphone waveform in dark mode</summary>

![Dark mixer showing the waveform above the Microphone slider](docs/images/audio-bridge-dark-en.png)

</details>

The **Microphone** slider under **Volume** controls outgoing audio from 0–1000%, default 100% (unchanged). The label also shows gain in dB. At 300% the gain is about +9.5 dB, at 500% it is +14 dB and at 1000% it is +20 dB. Zero is silent. **Reset 100%** restores unity. It works while connected, applies to newly captured audio, and saves automatically in `settings.json`. Older settings default to 100%.

Gain is applied after mono downmix, before resampling and AAC encoding. Changes ramp over 10 ms without an additional audio buffer; audio already queued or sent retains its previous level. Listening volume and the phone's volume are independent. Excessive boost saturates at the PCM limits and can distort: reduce the microphone level if this happens. Diagnostics record the microphone percentage and samples exceeding the PCM range after gain. No firmware update is needed.

## Sending quality · AAC comparison

If connected, press **Disconnect**. Open **Latency & quality** and select **Audio quality…**. Choose a setting, press **Save for next connection** and reconnect. The setting is saved in `settings.json`. The default is **Original PCM · No extra compression**. Choosing **AAC encode/decode · Experimental** affects only the audio you send.

- Sample rates: 16 / 24 / 32 / 44.1 / 48 kHz.
- AAC-LC target bitrates: 16 / 24 / 32 / 48 / 64 / 96 / 128 / 160 / 192 kbps (up to 96 kbps at 16 kHz, 128 kbps at 24 kHz). The actual average bitrate depends on the input and is recorded in the diagnostics.
- Path: input device → 48 kHz PCM → AAC encode and decode at the chosen rate → 48 kHz PCM → ESP32, in two FFmpeg child processes fed by a codec thread with a bounded queue. The microphone callback never runs AAC or an external program.
- The board's USB and Wi-Fi format stays 48 kHz mono PCM16. This does not reduce the network traffic or change the board's clock, nor does it control the encoder of the app recording on the device, which may compress again.
- The dialog shows how much audio each 1,024-sample AAC frame holds (21.3 ms at 48 kHz or 64.0 ms at 16 kHz). Preparing and decoding frames adds tens to hundreds of milliseconds. During a session, **Latency & quality** estimates the AAC send wait from pending and queued audio. End-to-end latency requires a separate measurement. Muting applies immediately, including to AAC output already queued.

AAC runs through `ffmpeg/ffmpeg.exe` in the app folder, a minimal LGPL build of FFmpeg shipped with its exact source (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)), so nothing else needs installing. No audio file is saved automatically. `--quality-self-test REPORT.json` checks the bundled encoder and decoder on a synthetic signal without opening a microphone or the network.

Automated AAC tests cover all offered settings, output length, bitrate and band limits, unchanged PCM, worker shutdown and errors, and four seconds of paced sending at each of the five sample rates. Real PC scheduling, the sound after the ESP32, and long sessions still need checking on hardware. AAC does not fix dropouts caused by buffer underruns.

## Development

```powershell
python -m pip install -r requirements.txt
sh tools/build_ffmpeg.sh ffmpeg        # e.g. in MSYS2 UCRT64; the AAC tests and feature use ffmpeg/ffmpeg.exe
python -m unittest discover
python app.py
python board_setup.py
python -m pip install pyinstaller==6.22.3
python -m PyInstaller --noconfirm --windowed --onedir --name ESP32AudioBridge app.py
python -m PyInstaller --noconfirm --windowed --onedir --name ESP32BoardSetup --contents-directory setup_files board_setup.py
```

The setup program installs firmware through the ESP32-S3's own ROM download mode (`esp_rom.py`): it resets the board into download mode with DTR/RTS, writes the bootloader, partition table and app (compressed, falling back to plain writes), checks each region by MD5 and resets into the new firmware. The settings partition in between is left alone unless you tick the reset option. It uploads no flasher stub. Settings use text commands on the same COM port (`@get`, `@set {json}`, `@new-password`, `@reboot`, `@help`), so a serial monitor works too.

`python app.py --self-test REPORT.json` checks all three tabs and enumerates audio devices in a hidden window. It reports the theme, whether the saved output was restored, and the audio quality settings. It opens no audio streams and does not poll the board.

### Offline UI previews

`tools/preview_docs.py` opens the real UI with temporary settings and sample data. It opens no audio devices, network connections or COM ports. Connect, save and install actions are disabled.

```powershell
python tools/preview_docs.py --view app --language en --panel volume --theme dark --capture build/audio-bridge-dark-en.png
python tools/preview_docs.py --view app --language en --state timeout --panel diagnostics --capture build/timeout-en.png
python tools/preview_docs.py --view setup --language en --capture build/setup-en.png
python tools/preview_docs.py --view quality --language en --scale 1.5 --capture build/quality-en.png
```

For the main window, `--panel` accepts `volume`, `quality` or `diagnostics` and `--state` accepts `connected`, `idle` or `timeout`. Use `--view quality` for the separate audio quality dialog, `--language ko` for Korean and `--scale 1.5` to simulate 150% scaling.

On Windows, `--capture` saves just the window's client area and exits. It requires Pillow with `ImageGrab.grab(window=...)` support. Omit it to keep the preview open until you close it. The `screenshot_app.py` and `screenshot_setup.py` wrappers use the same preview.

### Audio device test

`app.py --audio-self-test REPORT.json` briefly opens the saved devices on the real worker threads and checks sending against a local UDP test server. The output is silent; nothing is saved or sent to a board. On Windows the worker threads initialize COM before WASAPI and release it after the stream closes.

## Buffer test results

The same synthetic packets went through the PC playback callback before (`a80c588`) and after (`2014a6e`) the update. Each block represents 10 ms of audio. All 99 regression tests passed locally on Windows at `2014a6e`.

| Test | Before | After |
|---|---:|---:|
| Five packets arrive 5 ms before playback at each of three buffer settings | 15 silent blocks | 0 silent blocks |
| 40 ms buffer, sender clock 2% slower for 10 simulated minutes | 4 underruns | 0 underruns |
| 40 ms buffer, bursts of delay up to 60 ms | 4 silent blocks | 3 silent blocks |
| Five packets intentionally omitted | 5 silent blocks per setting | 5 silent blocks per setting |

Large delays and missing packets can still cause audible gaps. These checks do not measure live call latency or perceived quality. Run `python -B tools/stress_playback.py --drift-seconds 600` to repeat the [playback tests](tools/stress_playback.py) in virtual time without opening streams or sockets.

## What is tested

All 107 regression tests passed locally on Windows with the microphone meter. [Meter tests](test_mic_wave.py) cover the fixed centre line, silence, stale input, clipping, mute, tab changes and cleanup. In a separate offline comparison, the PCM bytes matched with and without metering at 44.1, 48 and 96 kHz. Actual call latency and sound quality still need hardware testing.

UI tests cover language switching without replacing the connection, saved preferences, translation coverage, microphone gain and device selection. Unit tests cover packet validation, session separation, sequence loss and reordering, and buffer expiry, plus a regression test that delays packets by up to 60 ms periodically over 30 virtual minutes. The installer is tested against a simulated ROM loader (download-mode reset, compressed and plain writes, MD5 checks, refusals and failures), and the firmware's password maker and COM command parser have C tests. These do not stand in for real Wi-Fi and USB hardware or long sessions.
The ESP32 firmware and its hardware test scripts are in [firmware/](firmware/).

This repository holds both the Windows app and the ESP32 firmware. The app ZIP comes from the **ESP32 Audio Bridge Windows** Actions workflow.
