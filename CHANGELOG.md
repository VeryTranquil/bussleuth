# Changelog

## 5.0.1

**Fixed**
- The app could fail to start with *"Failed to extract PySide6\QtOpenGL.pyd: decompression resulted in return code -1"* (usually caused by the antivirus scanning the temporary files). BusSleuth is now shipped as a folder instead of a single self-extracting `.exe`: it no longer unpacks anything at start-up, and it opens faster.
- The portable zip now contains a `BusSleuth` folder: unzip it and run `BusSleuth.exe` inside it.

## 5.0.0 — first public release

**New**
- New name: **BusSleuth** (formerly Modbus Diag), new icon and two-tone logo. Settings and profiles are migrated automatically on first start.
- Three more themes: **Tokyo Night**, **Sakura** (pink) and **Ember** (orange).
- English interface (menu ◐ → Language). Spanish remains the default; the installer sets the language you choose.
- **Light Modern** theme (VS Code light) next to Dark Modern and Solarized Light. Theme and language menu in the header; Ctrl+T cycles themes.
- **DEMO port**: simulated meter (Slave 1), water analyzer (Slave 2) and genset controller (Slave 5) to try the app without hardware (Help → Try without hardware).
- **Help menu**: keyboard shortcuts, open the app's log folder, copy diagnostic info for bug reports, About (version, licenses, disclaimer).
- Windows installer (Inno Setup, per-user, no admin rights) and version information in the `.exe`.
- GitHub Actions build: tests, `.exe`, installer, portable zip and SHA-256 checksums on every `vX.Y.Z` tag.

**Improved**
- Modbus TCP: default timeout 1000 ms, remembered separately from the serial timeout; diagnostics now point to too-short gateway timeouts; "connection refused" mentions busy or stale gateway connections.
- DF1 analyzer is labelled **Beta**.
- Many messages reworded and made translatable.

## 4.x — internal versions
- Modbus TCP and RTU over TCP, Dark Modern / Solarized Light themes, keyboard shortcuts.
- Passive DF1 analyzer (Wireshark captures and serial listening) with watched variables.
- Device profiles with literal/offset addressing, scanner, listen-only mode, strict response validation.
