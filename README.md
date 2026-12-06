# Home Assistant Add-on: Android & Shield Tools

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Home Assistant Add-on](https://img.shields.io/badge/Home%20Assistant-Add--on-41BDF5?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Architectures](https://img.shields.io/badge/Arch-amd64%20%7C%20aarch64-blue.svg)](#installation)

A Home Assistant OS (HassOS) Add-on providing **ADB**, **Fastboot**, **OpenSSH/SFTP (WinSCP)**, and an **Ingress Web Dashboard** to manage, debug, and flash Nvidia Shield and Android devices directly from your Home Assistant server.

## Why Use This Add-on?

- **Direct USB & Fastboot Passthrough**: Detects USB-connected devices in ADB, Fastboot, and Recovery modes right on your NUC/server (`/dev/bus/usb` + `SYS_RAWIO`).
- **Home Assistant Ingress UI**: Sidebar panel (`mdi:android`) with live `adb devices`, `fastboot devices`, `lsusb`, `logcat` viewer, `wget` downloader, and a Web Terminal.
- **Seamless WinSCP Integration**: Built-in SFTP server on port `2222` opening directly in `/share/android` with persistent SSH host keys across updates.
- **Persistent ADB Keys**: Keeps `/data/.android` keys across container rebuilds so you don't need to re-authorize USB debugging after every update.

## Installation

1. In Home Assistant, go to **Settings -> Add-ons -> Add-on Store**.
2. Click the top-right menu (**⋮**) -> **Repositories**.
3. Add:
   ```text
   https://github.com/adromir/ha-android-tools-addon
   ```
4. Install **Android & Shield Tools**, configure `ssh_password` or `ssh_authorized_keys`, and start the add-on.

## Usage

### Ingress Web UI

Open **Android Tools** from the Home Assistant sidebar to:
- View connected USB and TCP/IP ADB/Fastboot devices and trigger reboots (`System`, `Bootloader`, `Recovery`).
- Download LineageOS `.zip`s or TWRP `.img` files directly into `/share/android` via `wget`.
- Inspect `logcat` or run `adb` / `fastboot` commands in the Web Terminal.

### WinSCP File Transfer Example

- **Protocol**: `SFTP`
- **Host**: `<home-assistant-ip>`
- **Port**: `2222`
- **Username**: `android` (or configured `ssh_username`)
- **Remote directory**: `/share/android`

## Disclaimer

Flashing bootloaders, recoveries, or custom ROMs via `fastboot` and `adb` carries inherent risk of data loss or bricking devices if used improperly. Always verify checksums and device compatibility before flashing.

## License

MIT License — Author: **Adromir** (<https://github.com/adromir>)
