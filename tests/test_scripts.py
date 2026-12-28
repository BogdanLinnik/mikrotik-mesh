"""Перевірки без роутера. Запуск з кореня репозиторію: python -m unittest discover tests -v"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import generate  # noqa: E402
import live  # noqa: E402
import randomize  # noqa: E402
import traffic  # noqa: E402

ENV = ("ADMIN_PASSWORD=Test-Admin_123\nWIFI_PASSWORD=Test-Wifi_12345\nWIFI_SSID=Test_0000\n"
       "WAN_MAC=AA:BB:CC:DD:EE:FF\n")


def commands(text):
    """Рядки скрипта без коментарів і порожніх."""
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


def position(lines, start):
    return next(index for index, line in enumerate(lines) if line.startswith(start))


class Generate(unittest.TestCase):
    def build(self, env_bytes, *options):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = Path(directory.name) / ".env"
        env.write_bytes(env_bytes)
        out = Path(directory.name) / "out"
        subprocess.run([sys.executable, str(ROOT / "generate.py"), "--env", str(env), "--out", str(out)] + list(options),
                       check=True, stdout=subprocess.PIPE)
        return {path.stem: path.read_bytes() for path in out.glob("*.rsc")}

    def test_windows_env_file_and_lf_output(self):
        """.env з BOM і CRLF (Блокнот) читається, а результат однаковий на всіх ОС: з LF."""
        files = self.build(b"\xef\xbb\xbf" + ENV.replace("\n", "\r\n").encode())
        self.assertEqual(sorted(files), ["ac3-1", "ac3-2", "ax3-1", "ax3-2", "rb4011"])
        for data in files.values():
            self.assertNotIn(b"\r", data)

    def test_router_order(self):
        files = self.build(ENV.encode(), "--ipv6", "--clone-mac")
        lines = commands(files["rb4011"].decode("utf-8"))
        password = position(lines, "/user set admin password=")
        wan_client = position(lines, "/ip dhcp-client add interface=ether1")
        self.assertLess(password, wan_client)
        self.assertLess(position(lines, "/ip service disable"), wan_client)
        self.assertLess(position(lines, "/ip firewall filter"), wan_client)
        self.assertLess(position(lines, "/ip firewall nat"), wan_client)
        self.assertLess(position(lines, "/interface ethernet set ether1 mac-address="), wan_client)
        self.assertLess(position(lines, "/interface wifi set wifi1"), position(lines, "/ipv6 settings"))
        self.assertLess(position(lines, "/ipv6 firewall filter"), position(lines, "/ipv6 dhcp-client add"))

    def test_cap_order(self):
        lines = commands(self.build(ENV.encode())["ax3-1"].decode("utf-8"))
        password = position(lines, "/user set admin password=")
        self.assertLess(password, position(lines, "/ip dhcp-client add"))
        self.assertLess(password, position(lines, "add bridge=bridge interface=wifi1"))
        self.assertLess(position(lines, ":delay"), position(lines, "add bridge=bridge interface=wifi1"))
        self.assertEqual(lines[position(lines, "add bridge=bridge interface=wifi1") - 1], "/interface bridge port")


class Standalone(unittest.TestCase):
    build = Generate.build

    def test_access_points(self):
        files = self.build(ENV.encode(), "--standalone")
        self.assertEqual(sorted(files), ["ac3-1", "ac3-2"])
        lines = commands(files["ac3-1"].decode("utf-8"))
        accept = position(lines, "add action=accept signal-range=-80..0")
        self.assertEqual(lines[accept + 1], "add action=reject comment=min-signal-reject")
        self.assertLess(position(lines, "/user set admin password="), position(lines, "/ip dhcp-client add"))
        self.assertLess(accept, position(lines, "/interface wifi set [find]"))
        self.assertFalse(any("capsman" in line or "/ip firewall" in line for line in lines))

    def test_signal_rule_off(self):
        files = self.build(ENV.encode() + b"MIN_SIGNAL=off\n", "--standalone")
        self.assertNotIn("access-list", "\n".join(commands(files["ac3-1"].decode("utf-8"))))


class Randomize(unittest.TestCase):
    def test_keeps_line_endings(self):
        for newline in (b"\n", b"\r\n"):
            with tempfile.TemporaryDirectory() as directory:
                env = Path(directory) / ".env"
                env.write_bytes(ENV.encode().replace(b"\n", newline))
                with mock.patch.object(sys, "argv", ["randomize.py", "--env", str(env)]):
                    self.assertEqual(randomize.main(), 0)
                data = env.read_bytes()
                self.assertEqual(data.count(b"\n"), 4)
                self.assertEqual(data.count(b"\r\n"), 4 if newline == b"\r\n" else 0)


class Ssh(unittest.TestCase):
    """ssh підмінений: перевіряється, з якими параметрами його викликають."""

    def done(self, stdout="ok\n", code=0):
        return subprocess.CompletedProcess([], code, stdout=stdout)

    def test_router_output_is_utf8(self):
        with mock.patch.object(traffic.subprocess, "run", return_value=self.done()) as run:
            traffic.run_router("192.168.89.1", "admin", 1)
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")

    def test_live_without_multiplexing(self):
        with mock.patch.object(live.subprocess, "run", return_value=self.done("###ts\n###end\n")) as run:
            router = live.Router("192.168.89.1", "admin", multiplex=False)
            router.connect()
            self.assertIsNotNone(router.poll())
            router.close()
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertIn("BatchMode=yes", call.args[0])
            self.assertFalse(any("Control" in argument for argument in call.args[0]))

    def test_live_explains_missing_key(self):
        with mock.patch.object(live.subprocess, "run", return_value=self.done("", 255)):
            with self.assertRaises(SystemExit) as raised:
                live.Router("192.168.89.1", "admin", multiplex=False).connect()
        self.assertIn("ssh-keygen", str(raised.exception))

    def test_live_with_multiplexing(self):
        with mock.patch.object(live.subprocess, "run", return_value=self.done()) as run:
            router = live.Router("192.168.89.1", "admin", multiplex=True)
            router.connect()
            router.close()
        self.assertIn("ControlMaster=auto", run.call_args_list[0].args[0])
        self.assertIn("exit", run.call_args_list[-1].args[0])
        self.assertFalse(os.path.exists(router.directory))


if __name__ == "__main__":
    unittest.main()
