# Android & Shield Tools Add-on

Control, debug, and flash **Nvidia Shield** or any **Android** device directly from your Home Assistant host using **ADB**, **Fastboot**, an integrated **Ingress Web UI**, and **SFTP (WinSCP)**.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `ssh_username` | `android` | Username for SFTP/SSH access |
| `ssh_password` | `""` | Password for SFTP/SSH login |
| `ssh_authorized_keys` | `[]` | Public SSH keys for key-based authentication |
| `storage_path` | `/share/android` | Persistent directory for ROM zips and images |
| `adb_tcp_targets` | `[]` | Optional `IP:PORT` list to auto-connect on startup |

> **Security note**: The SFTP/SSH server stays disabled until either `ssh_password` or `ssh_authorized_keys` is configured.

## Connecting with WinSCP

1. Set **File protocol** to `SFTP`.
2. **Host name**: your Home Assistant IP/hostname.
3. **Port number**: `2222`.
4. **User name** & **Password** (or private key matching `ssh_authorized_keys`).
5. WinSCP opens directly in `/share/android`, ready to upload LineageOS `.zip`s or TWRP `.img` files.

## USB & Fastboot Notes (Nvidia Shield)

- Connect the Shield via USB to your Home Assistant host (e.g. NUC).
- Accept the USB Debugging prompt on the Shield TV once; ADB keys persist under `/data/.android`.
- For Fastboot/Bootloader flashing, open the Ingress Web Terminal and run commands inside `/share/android`:

```bash
fastboot devices
fastboot flash recovery twrp.img
```
