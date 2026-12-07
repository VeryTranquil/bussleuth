<p align="center"><img src="assets/app.png" width="96" alt=""></p>
<h1 align="center">BusSleuth</h1>
<p align="center">
Free Windows tool to diagnose <b>Modbus RTU</b> (RS-485) and <b>Modbus TCP</b> devices,<br>
with a passive <b>DF1 / Allen-Bradley</b> traffic analyzer (beta). English and Spanish.
</p>
<p align="center"><a href="docs/MANUAL.es.md">Manual en español</a> · <a href="CHANGELOG.md">Changelog</a> · <a href="LICENSE">MIT license</a></p>

![Live view](docs/screenshots/en_live.png)

## Why

> *Formerly "Modbus Diag". Settings and profiles from the old name are migrated automatically.*


When a PLC, meter, genset controller or water analyzer "doesn't answer", the usual tools only say *timeout*.
BusSleuth tells you **why**: wrong baud rate or parity, swapped A/B wires, wrong slave ID, off-by-one
addressing, word-swapped floats, a gateway timeout that is too short… and suggests the fix.

## Features

- **Modbus RTU** over any USB-RS485 adapter, **Modbus TCP**, and **RTU over TCP** for transparent gateways.
- **Device profiles** (register lists) with templates: generic, Eastron SDM630, ComAp InteliLite NT, HYDROGUARD HG-702.
  Literal or offset (30000 → 0) addressing, base-1 and 4xxxx references, U16/I16/U32/I32/F32/F64/ASCII/bits,
  all four byte orders, scales, bit names, read-only registers.
- **Live cards, register table and charts**, CSV recording and export.
- **Frame log** with decoding, filters and search, plus a **listen-only** mode that never transmits.
- **Diagnostics**: counters, latency, last-50 timeline and a *probable cause* panel that explains failures in plain language.
- **Scanner**: finds the baud rate, parity, stop bits and slave ID of an unknown device, and explores which addresses respond.
- **Safe by default**: writes (05/06/15/16) are locked behind a switch, every write asks for confirmation, read-only registers are protected.
- **DF1 analyzer (beta)**: opens Wireshark captures (.pcap/.pcapng) or listens to a serial port, decodes PCCC commands,
  addresses like `N7:0`, `F8:1`, `T4:0.ACC` and lets you **watch variables** with their current value. Never transmits.
- **DEMO port**: try everything without hardware (simulated meter, water analyzer and genset controller).
- Six themes: **Dark Modern**, **Tokyo Night**, **Sakura** (pink), **Ember** (orange), **Light Modern** and **Solarized Light**. Keyboard shortcuts for everything (F1).
- No telemetry, no account, no internet needed. A portable zip (unzip and run) or an installer that needs no admin rights.

| | |
|---|---|
| ![Registers](docs/screenshots/en_registers.png) | ![Charts](docs/screenshots/en_charts.png) |
| ![Diagnostics](docs/screenshots/en_diagnostics.png) | ![DF1 analyzer](docs/screenshots/en_df1.png) |

## Download

Get the latest **installer** (`BusSleuth-x.y.z-setup.exe`) or the **portable** zip from the
[Releases](https://github.com/VeryTranquil/bussleuth/releases) page. Windows 10/11, 64-bit.

> Windows SmartScreen may warn about an unknown publisher because the executable is not code-signed.
> Click *More info → Run anyway*, or verify the SHA-256 checksum published with each release.

**Language:** the ◐ button in the header → *English* / *Español*. The app offers to restart.

## Quick start

1. Plug in the USB-RS485 adapter (A+ to A/D+, B− to B/D−, common GND if available; 120 Ω termination at the bus ends).
2. Pick **Modbus RTU**, the COM port, baud rate, parity and the slave ID, and press **Connect**.
3. Choose or create a **profile** with the device's register map, or use **Scanner → Addresses** if you have no map.
4. If nothing answers, open **Diagnostics → Probable cause**, or run the **Scanner** to find the line settings.

No hardware at hand? **Help → Try without hardware (DEMO port)**.

## Run from source

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Tests: `pip install -r requirements-dev.txt` and `python -m pytest -q tests`.

## Build

- `build.bat` creates the virtual environment, runs the tests and builds `dist\BusSleuth\BusSleuth.exe` (folder build) with PyInstaller.
  If [Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed it also builds the installer.
- GitHub Actions (`.github/workflows/build.yml`) builds and tests on every push, and on a `vX.Y.Z` tag creates a draft
  release with the installer, the portable zip and SHA-256 checksums.
- Name, author, repository and support links live in one file: `modbusdiag/branding.py`.

## Translations

UI strings are written in Spanish in the code and wrapped in `tr()`. English lives in `modbusdiag/locales/en.json`
(template texts in `templates_en.json`). `python tools/i18n_keys.py` lists missing keys; a test fails if any is missing.
New languages: copy `en.json` to `xx.json`, translate the values and add the code to `LANGUAGES` in `modbusdiag/i18n.py`.

## Support

BusSleuth is free. If it saves you a trip to site, you can support it with a voluntary tip (see the ♥ button in the app
or the *Sponsor* button on GitHub). Bug reports and feature requests are welcome in [Issues](https://github.com/VeryTranquil/bussleuth/issues).

## License and credits

MIT — see [LICENSE](LICENSE). Third-party components (Qt/PySide6 under LGPL-3.0, pyqtgraph, NumPy, pySerial)
are listed in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).
Developed with the help of AI (Claude, by Anthropic).

Modbus is a trademark of Schneider Electric / Modbus Organization. ComAp, InteliLite, Allen-Bradley, SLC, MicroLogix,
RSLinx, Eastron, Lantronix and HYDROGUARD are trademarks of their respective owners. This project is not affiliated with them.

The software is provided "as is", without warranty. Writing to industrial equipment can change its configuration or
act on processes: use the write functions at your own risk.
