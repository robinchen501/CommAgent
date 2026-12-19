"""Unit tests for Volcengine TTS 2.0 integration and local say fallback."""
import array
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error

from tools.commvm import live_reply, manual_dot, reply_queue, routed_reply


def _make_pcm(samples=1600, amplitude=20000):
    arr = array.array("h", ((amplitude if (i % 2 == 0) else -amplitude) for i in range(samples)))
    return arr.tobytes()


class _FakeResponse:
    def __init__(self, lines, status=200):
        self._lines = [line.encode("utf-8") if isinstance(line, str) else line for line in lines]
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        return iter(self._lines)


class _FakeOpener:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.last_request = None
        self.last_timeout = None

    def open(self, req, timeout=None):
        self.last_request = req
        self.last_timeout = timeout
        if self.error is not None:
            raise self.error
        return self.response


class VolcengineTTSTests(unittest.TestCase):
    def test_render_volcengine_streams_pcm_and_normalizes(self):
        pcm = _make_pcm(samples=1600, amplitude=24000)
        part1 = base64.b64encode(pcm[:1600]).decode("ascii")
        part2 = base64.b64encode(pcm[1600:]).decode("ascii")
        lines = [
            json.dumps({"code": 0, "data": part1}) + "\n",
            "\n",
            json.dumps({"code": 0, "data": part2}) + "\n",
            json.dumps({"code": 20000000, "data": None}) + "\n",
        ]
        opener = _FakeOpener(response=_FakeResponse(lines))
        out = reply_queue.render_volcengine(
            "你好，测试一下火山语音。",
            "zh_female_xiaohe_uranus_bigtts",
            "secret-test-key-123",
            opener=opener,
        )
        req = opener.last_request
        self.assertEqual(req.full_url, reply_queue.VOLCENGINE_URL)
        self.assertEqual(req.get_method(), "POST")
        headers = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers["x-api-key"], "secret-test-key-123")
        self.assertEqual(headers["x-api-resource-id"], "seed-tts-2.0")
        self.assertNotIn("authorization", headers)
        payload = json.loads(req.data.decode("utf-8"))
        self.assertEqual(payload["req_params"]["speaker"], "zh_female_xiaohe_uranus_bigtts")
        self.assertEqual(payload["req_params"]["audio_params"], {"format": "pcm", "sample_rate": 8000})

        # Lead 3200 bytes silence + 3200 bytes PCM + tail 4000 bytes silence
        self.assertEqual(len(out), 3200 + len(pcm) + 4000)
        self.assertEqual(out[:3200], bytes(3200))
        self.assertEqual(out[-4000:], bytes(4000))
        body_samples = array.array("h", out[3200:-4000])
        self.assertLessEqual(max(map(abs, body_samples)), 14000)
        self.assertGreaterEqual(max(map(abs, body_samples)), 13900)

    def test_normalize_pcm_lifts_soft_opening_syllables_without_clipping(self):
        # 350ms quiet opening (amp=3000) + 650ms normal body (amp=12000)
        soft_head = _make_pcm(samples=2800, amplitude=3000)
        loud_body = _make_pcm(samples=5200, amplitude=12000)
        out = reply_queue._normalize_pcm(soft_head + loud_body, compress=True)
        body = array.array("h", out[3200:-4000])
        head_peak = max(map(abs, body[:2800]))
        tail_peak = max(map(abs, body[4400:]))
        # Opening boost lifts quiet onset significantly while staying strictly <= 14000
        self.assertLessEqual(max(map(abs, body)), 14000)
        self.assertGreater(head_peak, 8000)
        self.assertGreaterEqual(tail_peak, 13900)

    def test_render_volcengine_rejects_incomplete_or_error_stream(self):
        pcm = _make_pcm(samples=1000, amplitude=8000)
        part = base64.b64encode(pcm).decode("ascii")
        # Missing code 20000000 completion marker
        opener_incomplete = _FakeOpener(response=_FakeResponse([json.dumps({"code": 0, "data": part}) + "\n"]))
        with self.assertRaises(RuntimeError):
            reply_queue.render_volcengine("测试", "zh_female_xiaohe_uranus_bigtts", "k", opener=opener_incomplete)

        # Service error code
        opener_err = _FakeOpener(response=_FakeResponse([json.dumps({"code": 45000000, "message": "quota"}) + "\n"]))
        with self.assertRaises(RuntimeError):
            reply_queue.render_volcengine("测试", "zh_female_vv_uranus_bigtts", "k", opener=opener_err)

    def test_render_falls_back_to_local_when_key_missing(self):
        fake_local = bytes(3200) + _make_pcm(900, 8000) + bytes(4000)
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nonexistent.txt"
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("VOLCENGINE_TTS_API_KEY", None)
                with mock.patch.object(reply_queue, "render_local", return_value=fake_local) as local_mock:
                    buf = io.StringIO()
                    with mock.patch("sys.stdout", buf):
                        out = reply_queue.render(
                            "回退测试",
                            voice="zh_female_xiaohe_uranus_bigtts",
                            rate=190,
                            key_path=missing,
                        )
        self.assertEqual(out, fake_local)
        local_mock.assert_called_once_with("回退测试", "Tingting", 190)
        self.assertIn("自动回退本地语音", buf.getvalue())

    def test_render_falls_back_to_local_on_http_error_without_key_leak(self):
        fake_local = bytes(3200) + _make_pcm(900, 8000) + bytes(4000)
        secret = "DO-NOT-LEAK-THIS-KEY-987654"
        http_err = urllib.error.HTTPError(
            reply_queue.VOLCENGINE_URL, 429, "Too Many Requests", hdrs={}, fp=None
        )
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "key.txt"
            key_file.write_text(secret + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("VOLCENGINE_TTS_API_KEY", None)
                with mock.patch.object(reply_queue, "render_volcengine", side_effect=http_err), \
                     mock.patch.object(reply_queue, "render_local", return_value=fake_local) as local_mock:
                    buf = io.StringIO()
                    with mock.patch("sys.stdout", buf):
                        out = reply_queue.render(
                            "限流回退",
                            voice="zh_female_vv_uranus_bigtts",
                            rate=180,
                            key_path=key_file,
                        )
        self.assertEqual(out, fake_local)
        local_mock.assert_called_once_with("限流回退", "Tingting", 180)
        log = buf.getvalue()
        self.assertIn("HTTP 429", log)
        self.assertIn("自动回退本地语音", log)
        self.assertNotIn(secret, log)

    def test_local_voice_bypasses_volcengine(self):
        fake_local = bytes(3200) + _make_pcm(900, 8000) + bytes(4000)
        with mock.patch.object(reply_queue, "render_volcengine") as volc_mock, \
             mock.patch.object(reply_queue, "render_local", return_value=fake_local) as local_mock:
            out = reply_queue.render("本地测试", voice="Tingting", rate=180)
        self.assertEqual(out, fake_local)
        volc_mock.assert_not_called()
        local_mock.assert_called_once_with("本地测试", "Tingting", 180)

    def test_allowlists_accept_volcengine_voices(self):
        for voice in reply_queue.VOLCENGINE_VOICES:
            plan = {
                "enabled": True,
                "live": True,
                "persistentReplies": True,
                "voice": voice,
                "rate": 180,
                "limit": 300,
                "groups": {"codex": "codex"},
                "clients": {"codex": {"enabled": True, "dotMode": True, "chat": ""}},
            }
            _, settings = routed_reply.configuration(plan)
            self.assertEqual(settings["voice"], voice)

            with tempfile.TemporaryDirectory() as tmp:
                rt = Path(tmp)
                raw = json.dumps(plan).encode("utf-8")
                (rt / "reply-plan.json").write_bytes(raw)
                fp = hashlib.sha256(raw).hexdigest()
                bridge = manual_dot.ManualDotBridge(rt, None, None, "codex", plan_hash=fp)
                bridge.check_sources()
                self.assertEqual(bridge.plan["voice"], voice)

        # live_reply.load_bridge with normal codex followActive + Volcengine voice
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            plan = {
                "enabled": True,
                "live": True,
                "persistentReplies": True,
                "voice": "zh_female_vv_uranus_bigtts",
                "rate": 180,
                "limit": 300,
                "groups": {"codex": "codex"},
                "clients": {"codex": {"enabled": True, "followActive": True, "chat": ""}},
            }
            raw = json.dumps(plan).encode("utf-8")
            (rt / "reply-plan.json").write_bytes(raw)
            fp = hashlib.sha256(raw).hexdigest()
            bridge = live_reply.load_bridge(rt, None, None, fp)
            self.assertIsNotNone(bridge)
            self.assertEqual(bridge.plan["voice"], "zh_female_vv_uranus_bigtts")
            bridge.close()

        # Unknown voice is still rejected
        bad_plan = {
            "enabled": True,
            "voice": "unknown_voice",
            "rate": 180,
            "limit": 300,
            "groups": {"codex": "codex"},
        }
        with self.assertRaises(ValueError):
            routed_reply.configuration(bad_plan)


if __name__ == "__main__":
    unittest.main()
