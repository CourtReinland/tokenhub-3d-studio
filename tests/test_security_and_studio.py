#!/usr/bin/env python3
"""Localhost Host/Origin guards and studio payload wiring."""

import json
import os
import sys
import unittest
from io import BytesIO
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import hy3d_studio as studio
from charpipe.security import host_allowed, origin_allowed


class HostGuard(unittest.TestCase):
    def test_localhost_ok(self):
        self.assertTrue(host_allowed("127.0.0.1:8765", 8765))
        self.assertTrue(host_allowed("localhost:8765", 8765))
        self.assertFalse(host_allowed("evil.example:8765", 8765))
        self.assertFalse(host_allowed("127.0.0.1.attacker.test", 8765))
        self.assertFalse(host_allowed("", 8765))

    def test_origin(self):
        self.assertTrue(origin_allowed("http://127.0.0.1:8765", "", 8765))
        self.assertFalse(origin_allowed("http://evil.test", "", 8765))
        self.assertTrue(origin_allowed("", "", 8765))  # CLI


class StudioHandler(unittest.TestCase):
    def _req(self, method, path, host="127.0.0.1:8765", origin=None, body=b"{}"):
        class R(studio.Handler):
            def __init__(self):
                self.headers = {"Host": host}
                if origin:
                    self.headers["Origin"] = origin
                self.path = path
                self.wfile = BytesIO()
                self._code = None
                self.command = method
                self.request_version = "HTTP/1.1"
                self.rfile = BytesIO(body)
                if method == "POST":
                    self.headers["Content-Length"] = str(len(body))

            def send_response(self, code, message=None):
                self._code = code

            def send_header(self, k, v):
                pass

            def end_headers(self):
                pass

            def log_message(self, fmt, *args):
                pass

        return R()

    def test_rejects_bad_host(self):
        h = self._req("GET", "/")
        h.headers["Host"] = "evil.example"
        h.do_GET()
        self.assertEqual(h._code, 421)

    def test_rejects_cross_origin_post(self):
        h = self._req("POST", "/api/jobs", origin="http://evil.test")
        # Handler reads Content-Length from headers dict — our fake uses .headers as dict
        h.headers["Content-Length"] = "2"
        h.rfile = BytesIO(b"{}")
        h.do_POST()
        self.assertEqual(h._code, 403)

    def test_homepage_ok(self):
        h = self._req("GET", "/")
        h.do_GET()
        self.assertEqual(h._code, 200)
        page = h.wfile.getvalue().decode("utf-8", "replace")
        self.assertIn("data-tab=\"workbench\"", page)
        self.assertIn("pane-workbench", page)
        self.assertIn("/api/charpipe/doctor", page)

    def test_doctor_endpoint(self):
        h = self._req("GET", "/api/charpipe/doctor")
        h.do_GET()
        self.assertEqual(h._code, 200)
        body = json.loads(h.wfile.getvalue().decode("utf-8"))
        ids = {t["id"] for t in body["tools"]}
        self.assertIn("local.selfcheck", ids)
        self.assertIn("angelo.lite.check", ids)
        self.assertTrue(body["safety"]["reference_models_never_leave_the_machine"])


class StudioSubmitUsesPayloadBuilder(unittest.TestCase):
    def test_express_job_does_not_send_face_count(self):
        captured = {}

        class FakeClient:
            def __init__(self, host, key):
                captured["host"] = host

            def submit(self, payload):
                captured["payload"] = payload
                return {"id": "T1", "status": "queued"}

        req = {
            "_ephemeral": True,
            "api_key": "k",
            "host": "https://tokenhub-intl.tencentcloudmaas.com",
            "out_dir": "/tmp/hy3d-test-out",
            "model": "hy-3d-express",
            "job_name": "x",
            "generate_type": "Normal",
            "face_count": 80000,
            "views": {"front": {"name": "a.png", "data_b64": "data:image/png;base64,AAA"}},
        }
        with mock.patch.object(studio, "TokenHubClient", FakeClient), mock.patch.object(studio, "poll_and_download"), mock.patch.object(studio, "persist_jobs"):
            studio.run_submit_job("loc1", req)
        p = captured["payload"]
        self.assertNotIn("face_count", p)
        self.assertNotIn("generate_type", p)
        self.assertEqual(p["model"], "hy-3d-express")
        job = studio.JOBS["loc1"]
        self.assertEqual(job.get("task_id"), "T1")


if __name__ == "__main__":
    unittest.main()
