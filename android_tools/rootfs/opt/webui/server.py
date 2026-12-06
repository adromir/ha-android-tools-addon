"""Home Assistant Ingress Web UI backend for Android & Nvidia Shield Tools."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import struct
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from aiohttp import WSMsgType, web

try:
    import fcntl
    import pty
    import termios
except ImportError:  # Windows test environment
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]

STORAGE_PATH = Path(os.environ.get("ANDROID_TOOLS_STORAGE", "/share/android"))
STATIC_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = int(os.environ.get("INGRESS_PORT", "8099"))

ALLOWED_DEVICE_ACTIONS: dict[tuple[str, str], list[str]] = {
    ("adb", "reboot"): ["reboot"],
    ("adb", "reboot-bootloader"): ["reboot", "bootloader"],
    ("adb", "reboot-recovery"): ["reboot", "recovery"],
    ("fastboot", "reboot"): ["reboot"],
    ("fastboot", "reboot-bootloader"): ["reboot-bootloader"],
    ("fastboot", "getvar-all"): ["getvar", "all"],
}

TARGET_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+(:\d{1,5})?$")
SERIAL_PATTERN = re.compile(r"^[a-zA-Z0-9._:-]+$")


async def run_subprocess(
    *args: str,
    cwd: Path | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Execute a subprocess without a shell and return exit code and output."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(cwd) if cwd else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return {
            "returncode": proc.returncode or 0,
            "stdout": stdout.decode("utf-8", errors="replace"),
            "stderr": stderr.decode("utf-8", errors="replace"),
        }
    except FileNotFoundError:
        return {"returncode": 127, "stdout": "", "stderr": f"Command not found: {args[0]}"}
    except asyncio.TimeoutError:
        return {"returncode": 124, "stdout": "", "stderr": f"Command timed out after {timeout}s"}


def safe_storage_child(storage_root: Path, filename: str) -> Path:
    """Resolve a filename inside storage_root and reject path traversal."""
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        raise ValueError("Invalid filename")
    root_resolved = storage_root.resolve()
    candidate = (root_resolved / filename).resolve()
    if not candidate.is_relative_to(root_resolved) or candidate == root_resolved:
        raise ValueError("Path escapes storage directory")
    return candidate


def parse_adb_devices(output: str) -> list[dict[str, str]]:
    """Parse `adb devices -l` output into structured device entries."""
    devices: list[dict[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        devices.append(
            {
                "serial": parts[0],
                "state": parts[1],
                "details": " ".join(parts[2:]),
            }
        )
    return devices


def parse_fastboot_devices(output: str) -> list[dict[str, str]]:
    """Parse `fastboot devices` output into structured device entries."""
    devices: list[dict[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(maxsplit=1)
        devices.append(
            {
                "serial": parts[0],
                "state": parts[1] if len(parts) > 1 else "fastboot",
            }
        )
    return devices


def get_storage_dir(app: web.Application) -> Path:
    """Return configured storage directory and ensure it exists."""
    storage_dir: Path = app["storage_path"]
    storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir


async def handle_index(_request: web.Request) -> web.FileResponse:
    """Serve the single-page Ingress Web UI."""
    return web.FileResponse(STATIC_DIR / "index.html")


async def handle_status(request: web.Request) -> web.Response:
    """Return ADB devices, Fastboot devices, USB devices, and storage info."""
    runner = request.app["run_subprocess"]
    adb_res, fb_res, usb_res = await asyncio.gather(
        runner("adb", "devices", "-l"),
        runner("fastboot", "devices"),
        runner("lsusb"),
    )
    storage_dir = get_storage_dir(request.app)
    return web.json_response(
        {
            "storage_path": str(storage_dir),
            "adb_devices": parse_adb_devices(adb_res["stdout"]),
            "fastboot_devices": parse_fastboot_devices(fb_res["stdout"]),
            "usb_raw": usb_res["stdout"].strip() or usb_res["stderr"].strip(),
        }
    )


async def handle_adb_connect(request: web.Request) -> web.Response:
    """Connect or disconnect an ADB over TCP/IP target."""
    data = await request.json()
    target = str(data.get("target", "")).strip()
    mode = str(data.get("mode", "connect")).strip()
    if mode not in ("connect", "disconnect") or not TARGET_PATTERN.match(target):
        return web.json_response({"error": "Invalid target or mode"}, status=400)
    res = await request.app["run_subprocess"]("adb", mode, target, timeout=15)
    return web.json_response(res)


async def handle_device_action(request: web.Request) -> web.Response:
    """Run an allowlisted ADB or Fastboot action for a specific serial."""
    data = await request.json()
    tool = str(data.get("tool", "")).strip()
    action = str(data.get("action", "")).strip()
    serial = str(data.get("serial", "")).strip()
    cmd_args = ALLOWED_DEVICE_ACTIONS.get((tool, action))
    if not cmd_args:
        return web.json_response({"error": "Unsupported device action"}, status=400)
    args: list[str] = [tool]
    if serial:
        if not SERIAL_PATTERN.match(serial):
            return web.json_response({"error": "Invalid device serial"}, status=400)
        args.extend(["-s", serial])
    args.extend(cmd_args)
    res = await request.app["run_subprocess"](*args, timeout=30)
    return web.json_response(res)


async def handle_logcat(request: web.Request) -> web.Response:
    """Fetch recent logcat lines from an ADB device."""
    serial = request.query.get("serial", "").strip()
    raw_lines = request.query.get("lines", "150").strip()
    try:
        lines = max(10, min(1000, int(raw_lines)))
    except ValueError:
        return web.json_response({"error": "Invalid lines parameter"}, status=400)

    args: list[str] = ["adb"]
    if serial:
        if not SERIAL_PATTERN.match(serial):
            return web.json_response({"error": "Invalid device serial"}, status=400)
        args.extend(["-s", serial])
    args.extend(["logcat", "-d", "-t", str(lines)])
    res = await request.app["run_subprocess"](*args, timeout=20)
    return web.json_response(res)


async def handle_files_list(request: web.Request) -> web.Response:
    """List files stored in the persistent Android storage directory."""
    storage_dir = get_storage_dir(request.app)
    items: list[dict[str, Any]] = []
    for entry in sorted(storage_dir.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith("."):
            continue
        stat = entry.stat()
        items.append(
            {
                "name": entry.name,
                "is_dir": entry.is_dir(),
                "size": stat.st_size,
                "modified": int(stat.st_mtime),
            }
        )
    return web.json_response({"storage_path": str(storage_dir), "files": items})


async def handle_files_download(request: web.Request) -> web.Response:
    """Download a ROM, recovery image, or payload via wget into storage_path."""
    data = await request.json()
    url = str(data.get("url", "")).strip()
    filename = str(data.get("filename", "")).strip()

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return web.json_response({"error": "Only valid http/https URLs are supported"}, status=400)

    if not filename:
        filename = Path(parsed.path).name or "download.bin"

    storage_dir = get_storage_dir(request.app)
    try:
        dest = safe_storage_child(storage_dir, filename)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)

    res = await request.app["run_subprocess"](
        "wget",
        "-q",
        "-O",
        str(dest),
        url,
        cwd=storage_dir,
        timeout=300,
    )
    return web.json_response({"filename": dest.name, **res})


async def handle_files_delete(request: web.Request) -> web.Response:
    """Delete a file from the persistent Android storage directory."""
    name = request.query.get("name", "").strip()
    storage_dir = get_storage_dir(request.app)
    try:
        target = safe_storage_child(storage_dir, name)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)

    if not target.exists() or target.is_dir():
        return web.json_response({"error": "File not found"}, status=404)
    target.unlink()
    return web.json_response({"deleted": name})


async def handle_files_action(request: web.Request) -> web.Response:
    """Run one-click adb sideload or adb install -r on a file in storage_path."""
    data = await request.json()
    name = str(data.get("name", "")).strip()
    action = str(data.get("action", "")).strip()
    serial = str(data.get("serial", "")).strip()

    if action not in ("sideload", "install"):
        return web.json_response({"error": "Unsupported file action"}, status=400)

    storage_dir = get_storage_dir(request.app)
    try:
        target = safe_storage_child(storage_dir, name)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)

    if not target.exists() or target.is_dir():
        return web.json_response({"error": "File not found"}, status=404)

    args: list[str] = ["adb"]
    if serial:
        if not SERIAL_PATTERN.match(serial):
            return web.json_response({"error": "Invalid device serial"}, status=400)
        args.extend(["-s", serial])

    if action == "sideload":
        args.extend(["sideload", str(target)])
    else:
        args.extend(["install", "-r", str(target)])

    res = await request.app["run_subprocess"](*args, cwd=storage_dir, timeout=300)
    return web.json_response({"filename": name, "action": action, **res})


async def handle_terminal(request: web.Request) -> web.Response:
    """Execute a shell command inside the storage directory for web terminal access."""
    data = await request.json()
    command = str(data.get("command", "")).strip()
    if not command:
        return web.json_response({"error": "Command is required"}, status=400)

    storage_dir = get_storage_dir(request.app)
    res = await request.app["run_subprocess"](
        "/bin/bash",
        "-lc",
        command,
        cwd=storage_dir,
        timeout=120,
    )
    return web.json_response(res)


def _set_pty_size(fd: int, rows: int, cols: int) -> None:
    """Update kernel PTY window dimensions."""
    if fcntl is None or termios is None:
        return
    rows = max(1, min(500, rows))
    cols = max(1, min(500, cols))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


async def handle_terminal_ws(request: web.Request) -> web.WebSocketResponse:
    """Provide an interactive PTY bash session over WebSocket for xterm.js."""
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)

    if pty is None or fcntl is None or termios is None:
        await ws.send_str("Interactive PTY terminal is only supported on Linux.\r\n")
        await ws.close()
        return ws

    storage_dir = get_storage_dir(request.app)
    master_fd, slave_fd = pty.openpty()
    _set_pty_size(master_fd, 24, 80)

    def _setup_slave() -> None:
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"

    proc = await asyncio.create_subprocess_exec(
        "/bin/bash",
        "-l",
        cwd=str(storage_dir),
        env=env,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        preexec_fn=_setup_slave,
        close_fds=True,
    )
    os.close(slave_fd)
    os.set_blocking(master_fd, False)

    loop = asyncio.get_running_loop()

    def _on_pty_output() -> None:
        try:
            data = os.read(master_fd, 4096)
        except OSError:
            data = b""
        if not data:
            loop.remove_reader(master_fd)
            asyncio.create_task(ws.close())
            return
        asyncio.create_task(ws.send_bytes(data))

    loop.add_reader(master_fd, _on_pty_output)

    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                text = msg.data
                if text.startswith("{"):
                    try:
                        payload = json.loads(text)
                        if payload.get("type") == "resize":
                            _set_pty_size(
                                master_fd,
                                int(payload.get("rows", 24)),
                                int(payload.get("cols", 80)),
                            )
                            continue
                    except (ValueError, TypeError):
                        pass
                os.write(master_fd, text.encode("utf-8"))
            elif msg.type == WSMsgType.BINARY:
                os.write(master_fd, msg.data)
            elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                break
    finally:
        loop.remove_reader(master_fd)
        try:
            os.close(master_fd)
        except OSError:
            pass
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except asyncio.TimeoutError:
                proc.kill()
    return ws


@web.middleware
async def normalize_ingress_path(request: web.Request, handler: Any) -> web.StreamResponse:
    """Collapse duplicate slashes (e.g. // from Ingress) before routing."""
    raw_path = request.rel_url.path
    if "//" in raw_path:
        collapsed = re.sub(r"/+", "/", raw_path)
        request = request.clone(rel_url=request.rel_url.with_path(collapsed))
        return await request.app._handle(request)
    return await handler(request)


def create_app(
    storage_path: Path | None = None,
    runner: Any = None,
) -> web.Application:
    """Create and configure the aiohttp web application."""
    app = web.Application(middlewares=[normalize_ingress_path])
    app["storage_path"] = storage_path or STORAGE_PATH
    app["run_subprocess"] = runner or run_subprocess

    app.router.add_get("/", handle_index)
    app.router.add_get("/index.html", handle_index)
    vendor_dir = STATIC_DIR / "vendor"
    if vendor_dir.is_dir():
        app.router.add_static("/vendor", vendor_dir)
    app.router.add_get("/api/status", handle_status)
    app.router.add_post("/api/adb/connect", handle_adb_connect)
    app.router.add_post("/api/device/action", handle_device_action)
    app.router.add_get("/api/logcat", handle_logcat)
    app.router.add_get("/api/files", handle_files_list)
    app.router.add_post("/api/files/download", handle_files_download)
    app.router.add_post("/api/files/action", handle_files_action)
    app.router.add_delete("/api/files", handle_files_delete)
    app.router.add_post("/api/terminal", handle_terminal)
    app.router.add_get("/api/terminal/ws", handle_terminal_ws)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=DEFAULT_PORT)
