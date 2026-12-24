import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ptt_android_live as live


class FakeStopping:
    def __init__(self, max_waits=20):
        self.waits = []
        self.stopped = False
        self.max_waits = max_waits

    def is_set(self):
        return self.stopped

    def wait(self, timeout):
        self.waits.append(timeout)
        if len(self.waits) >= self.max_waits:
            self.stopped = True
            return True
        return False


class ReconnectLogicTests(unittest.TestCase):
    def test_emulator_adb_state_variants(self):
        with mock.patch.object(live, "LAB_ADB", Path("/bin/sh")):
            ok = subprocess.CompletedProcess([], 0, stdout="device\n", stderr="")
            with mock.patch.object(live.subprocess, "run", return_value=ok):
                self.assertEqual(live.emulator_adb_state(), "device")

            missing = subprocess.CompletedProcess([], 1, stdout="", stderr="adb: device 'emulator-5588' not found\n")
            with mock.patch.object(live.subprocess, "run", return_value=missing):
                self.assertEqual(live.emulator_adb_state(), "missing")

            offline = subprocess.CompletedProcess([], 1, stdout="", stderr="adb: device offline\n")
            with mock.patch.object(live.subprocess, "run", return_value=offline):
                self.assertEqual(live.emulator_adb_state(), "offline")

            with mock.patch.object(live.subprocess, "run", side_effect=subprocess.TimeoutExpired(["adb"], 3)):
                self.assertEqual(live.emulator_adb_state(), "timeout")

    def test_format_stream_error_avoids_verbose_command_dump(self):
        err_with_stderr = subprocess.CalledProcessError(
            1,
            ["/very/long/path/adb", "-P", "5059", "-s", "emulator-5588", "push", "a", "b"],
            stderr="adb: error: device 'emulator-5588' not found\n",
        )
        self.assertEqual(live._format_stream_error(err_with_stderr), "adb: error: device 'emulator-5588' not found")

        err_no_stderr = subprocess.CalledProcessError(
            1,
            ["/very/long/path/adb", "-P", "5059", "-s", "emulator-5588", "push", "a", "b"],
            stderr="",
        )
        self.assertEqual(live._format_stream_error(err_no_stderr), "adb push 失败（退出码 1）")

    def test_offline_suppresses_spam_and_recovers_cleanly(self):
        stopping = FakeStopping(max_waits=6)
        states = iter(["missing", "missing", "missing", "missing", "device"])
        clock = iter([100.0, 102.0, 107.0, 410.0, 425.0, 425.0])
        sessions = []

        def fake_session(*_args):
            sessions.append(True)
            stopping.stopped = True

        ok_proc = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        buf = io.StringIO()
        with (
            mock.patch("ptt_doubao.DoubaoTranscriber.invoke", return_value=ok_proc),
            mock.patch.object(live, "emulator_adb_state", side_effect=lambda: next(states)),
            mock.patch.object(live.time, "monotonic", side_effect=lambda: next(clock)),
            mock.patch.object(live, "_stream_session", side_effect=fake_session),
            redirect_stdout(buf),
        ):
            live.run_android_live(stopping)

        output = buf.getvalue()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(stopping.waits, [2.0, 5.0, 10.0, 15.0])
        self.assertEqual(output.count("暂停重连刷屏"), 1)
        self.assertEqual(output.count("仍在等待 Android 35 模拟器"), 1)
        self.assertIn("已上线 · 正在恢复实时音频流", output)

    def test_mid_session_emulator_exit_switches_to_silent_wait(self):
        stopping = FakeStopping(max_waits=3)
        states = iter(["device", "missing", "missing", "missing"])
        clock = iter([10.0, 20.0, 22.0, 27.0])

        def crash_session(*_args):
            raise subprocess.CalledProcessError(1, ["adb", "push"], stderr="device not found")

        ok_proc = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        buf = io.StringIO()
        with (
            mock.patch("ptt_doubao.DoubaoTranscriber.invoke", return_value=ok_proc),
            mock.patch.object(live, "emulator_adb_state", side_effect=lambda: next(states)),
            mock.patch.object(live.time, "monotonic", side_effect=lambda: next(clock)),
            mock.patch.object(live, "_stream_session", side_effect=crash_session),
            redirect_stdout(buf),
        ):
            live.run_android_live(stopping)

        output = buf.getvalue()
        self.assertEqual(output.count("暂停重连刷屏"), 1)
        self.assertEqual(stopping.waits, [2.0, 5.0, 10.0])
        self.assertNotIn("returned non-zero exit status", output)


if __name__ == "__main__":
    unittest.main()
