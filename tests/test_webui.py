"""Unit and manifest validation tests for ha-android-tools-addon."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from aiohttp.test_utils import TestClient, TestServer

ROOT_DIR = Path(__file__).resolve().parent.parent
ADDON_DIR = ROOT_DIR / "android_tools"
SERVER_PATH = ADDON_DIR / "rootfs" / "opt" / "webui" / "server.py"

SPEC = importlib.util.spec_from_file_location("webui_server", SERVER_PATH)
assert SPEC is not None and SPEC.loader is not None
webui_server = importlib.util.module_from_spec(SPEC)
sys.modules["webui_server"] = webui_server
SPEC.loader.exec_module(webui_server)


class TestAddonManifests(unittest.TestCase):
    """Validate add-on YAML manifests, translations, and Ingress paths."""

    def test_manifests_are_valid_yaml(self) -> None:
        repo_cfg = yaml.safe_load((ROOT_DIR / "repository.yaml").read_text(encoding="utf-8"))
        self.assertTrue(repo_cfg["name"])
        self.assertTrue(repo_cfg["maintainer"])

        addon_cfg = yaml.safe_load((ADDON_DIR / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(addon_cfg["slug"], "android_tools")
        self.assertTrue(addon_cfg["ingress"])
        self.assertEqual(addon_cfg["ingress_port"], 8099)
        self.assertTrue(addon_cfg["usb"])
        self.assertIn("/dev/bus/usb", addon_cfg["devices"])
        self.assertIn("SYS_RAWIO", addon_cfg["privileged"])
        self.assertIn("share:rw", addon_cfg["map"])
        self.assertIn("2222/tcp", addon_cfg["ports"])

        build_cfg = yaml.safe_load((ADDON_DIR / "build.yaml").read_text(encoding="utf-8"))
        self.assertIn("amd64", build_cfg["build_from"])
        self.assertIn("aarch64", build_cfg["build_from"])

        for lang in ("en", "de"):
            trans = yaml.safe_load(
                (ADDON_DIR / "translations" / f"{lang}.yaml").read_text(encoding="utf-8")
            )
            self.assertIn("configuration", trans)

    def test_index_uses_relative_ingress_api_paths(self) -> None:
        html = (ADDON_DIR / "rootfs" / "opt" / "webui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("./api/", html)
        self.assertIn("./vendor/xterm.js", html)
        self.assertIn("api/terminal/ws", html)
        self.assertIn("files/action", html)
        self.assertNotIn("adb/connect", html)
        self.assertNotIn('"/api/', html)

    def test_parse_devices_helpers(self) -> None:
        adb_out = (
            "List of devices attached\n"
            "192.168.1.50:5555      device product:darcy model:SHIELD_Android_TV\n"
            "SHIELD12345            unauthorized usb:1-2\n"
        )
        adb_devices = webui_server.parse_adb_devices(adb_out)
        self.assertEqual(len(adb_devices), 2)
        self.assertEqual(adb_devices[0]["serial"], "192.168.1.50:5555")
        self.assertEqual(adb_devices[0]["state"], "device")
        self.assertIn("SHIELD_Android_TV", adb_devices[0]["details"])

        fb_devices = webui_server.parse_fastboot_devices("SHIELD12345\tfastboot\n")
        self.assertEqual(fb_devices, [{"serial": "SHIELD12345", "state": "fastboot"}])

    def test_safe_storage_child_rejects_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self.assertRaises(ValueError):
                webui_server.safe_storage_child(tmp_path, "../etc/passwd")
            with self.assertRaises(ValueError):
                webui_server.safe_storage_child(tmp_path, "sub/file.zip")
            valid = webui_server.safe_storage_child(tmp_path, "lineage.zip")
            self.assertEqual(valid, tmp_path.resolve() / "lineage.zip")


class TestWebUiEndpoints(unittest.IsolatedAsyncioTestCase):
    """Test Ingress Web UI API routes with mocked subprocess runner."""

    async def test_webui_endpoints(self) -> None:
        calls: list[tuple[str, ...]] = []

        async def fake_runner(*args: str, cwd: Path | None = None, timeout: int = 30):
            calls.append(args)
            if args[:2] == ("adb", "devices"):
                return {
                    "returncode": 0,
                    "stdout": "List of devices attached\nSHIELD1\tdevice model:SHIELD\n",
                    "stderr": "",
                }
            if args[:2] == ("fastboot", "devices"):
                return {"returncode": 0, "stdout": "SHIELD1\tfastboot\n", "stderr": ""}
            if args[0] == "lsusb":
                return {"returncode": 0, "stdout": "Bus 001 Device 002: NVIDIA Corp.\n", "stderr": ""}
            if args[0] == "wget":
                Path(args[3]).write_bytes(b"rom-data")
                return {"returncode": 0, "stdout": "", "stderr": ""}
            return {"returncode": 0, "stdout": "ok", "stderr": ""}

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            app = webui_server.create_app(storage_path=tmp_path, runner=fake_runner)
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/")
                self.assertEqual(resp.status, 200)

                resp_double = await client.get("//")
                self.assertEqual(resp_double.status, 200)

                resp_index = await client.get("/index.html")
                self.assertEqual(resp_index.status, 200)

                status = await (await client.get("/api/status")).json()
                self.assertEqual(status["adb_devices"][0]["serial"], "SHIELD1")
                self.assertEqual(status["fastboot_devices"][0]["state"], "fastboot")
                self.assertIn("NVIDIA", status["usb_raw"])

                dl = await (
                    await client.post(
                        "/api/files/download",
                        json={"url": "https://example.com/lineage.zip"},
                    )
                ).json()
                self.assertEqual(dl["filename"], "lineage.zip")

                files = await (await client.get("/api/files")).json()
                self.assertEqual([f["name"] for f in files["files"]], ["lineage.zip"])

                bad_action = await client.post(
                    "/api/device/action",
                    json={"tool": "adb", "action": "rm-rf"},
                )
                self.assertEqual(bad_action.status, 400)

                good_action = await client.post(
                    "/api/device/action",
                    json={"tool": "adb", "serial": "SHIELD1", "action": "reboot-bootloader"},
                )
                self.assertEqual(good_action.status == 200, True)
                self.assertIn(("adb", "-s", "SHIELD1", "reboot", "bootloader"), calls)

                sideload_res = await client.post(
                    "/api/files/action",
                    json={"name": "lineage.zip", "action": "sideload", "serial": "SHIELD1"},
                )
                self.assertEqual(sideload_res.status, 200)
                self.assertIn(("adb", "-s", "SHIELD1", "sideload", str(tmp_path.resolve() / "lineage.zip")), calls)

                (tmp_path / "app.apk").write_bytes(b"apk-data")
                install_res = await client.post(
                    "/api/files/action",
                    json={"name": "app.apk", "action": "install"},
                )
                self.assertEqual(install_res.status, 200)
                self.assertIn(("adb", "install", "-r", str(tmp_path.resolve() / "app.apk")), calls)

                bad_file_action = await client.post(
                    "/api/files/action",
                    json={"name": "../etc/passwd", "action": "sideload"},
                )
                self.assertEqual(bad_file_action.status, 400)

                del_res = await client.delete("/api/files?name=lineage.zip")
                self.assertEqual(del_res.status, 200)
                self.assertFalse((tmp_path / "lineage.zip").exists())

    @unittest.skipIf(sys.platform == "win32", "PTY WebSocket requires Linux")
    async def test_terminal_websocket_pty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = webui_server.create_app(storage_path=Path(tmp))
            async with TestClient(TestServer(app)) as client:
                async with client.ws_connect("/api/terminal/ws") as ws:
                    await ws.send_str('{"type":"resize","cols":100,"rows":30}')
                    await ws.send_str("echo PTY_OK_123\n")
                    collected = ""
                    for _ in range(15):
                        msg = await ws.receive(timeout=2)
                        if msg.data:
                            chunk = msg.data.decode("utf-8", errors="replace") if isinstance(msg.data, bytes) else str(msg.data)
                            collected += chunk
                            if "PTY_OK_123" in collected:
                                break
                    self.assertIn("PTY_OK_123", collected)


if __name__ == "__main__":
    unittest.main()
