#!/usr/bin/env python3
"""Mocked TokenHub generate → retopo → rig_check → rig → animate. No paid calls."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.client import TokenHubClient, TokenHubError, request_json
from charpipe.payloads import build_generate_payload, build_postprocess_payload
from charpipe.pipeline import chain_input, default_plan, estimate_pipeline, load_stage, run_stage
from charpipe.projects import new_project


class FakeHub:
    def __init__(self):
        self.submits = []
        self.queries = []

    def opener(self, url, payload, api_key, **kw):
        if url.endswith("/submit"):
            if kw.get("retries"):
                raise AssertionError("submit must not retry")
            if kw.get("idempotent"):
                raise AssertionError("submit is not idempotent")
            self.submits.append(payload)
            tid = f"task-{len(self.submits):04d}"
            return {"id": tid, "status": "queued", "object": "3d_job", "request_id": "r-" + tid}
        if url.endswith("/query"):
            self.queries.append(payload)
            model = payload["model"]
            tid = payload["id"]
            if model == "tripo-3d-rigging-check":
                return {"status": "completed", "output": {"riggable": True, "rig_type": "biped"}, "credits_consumed": 1}
            return {
                "status": "completed",
                "output": {"model_url": f"https://example.invalid/{tid}.glb", "rendered_image_url": "https://example.invalid/p.png"},
                "credits_consumed": 3,
            }
        raise RuntimeError(url)


class SubmitRetryGuard(unittest.TestCase):
    def test_request_json_refuses_retry_on_non_idempotent(self):
        with self.assertRaises(TokenHubError):
            request_json("https://example.invalid/v1/api/3d/submit", {}, "k", retries=3, idempotent=False)


class MockChain(unittest.TestCase):
    def test_full_chain_persists_and_does_not_resubmit(self):
        fake = FakeHub()
        client = TokenHubClient("https://tokenhub-intl.tencentcloudmaas.com", "test-key", opener=fake.opener)
        downloaded = []

        def dl(url, dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            open(dest, "wb").write(b"glb-bytes")
            downloaded.append((url, dest))
            return dest

        with tempfile.TemporaryDirectory() as td:
            proj = new_project("mockchar", root=td)
            pd = proj["path"]
            gen_req = {
                "model": "tripo-3d-3.1",
                "views": {"front": {"url": "https://example.invalid/front.png"}, "back": {"url": "https://example.invalid/back.png"}},
                "tripo_face_limit": 80000,
            }
            rec = run_stage(pd, "generate", gen_req, client, downloader=dl, sleep=0)
            self.assertEqual(rec["status"], "completed")
            self.assertEqual(len(fake.submits), 1)
            self.assertIsInstance(fake.submits[0]["inputs"], list)

            # Resume completed stage: no second submit
            rec2 = run_stage(pd, "generate", gen_req, client, downloader=dl, sleep=0)
            self.assertEqual(len(fake.submits), 1)
            self.assertIn("Already completed", rec2["message"])

            prev = rec
            chained = chain_input("retopo", prev)
            self.assertFalse(chained["hosting"]["required"])
            retopo_req = {"model": "tripo-3d-retopology", "input": chained["input"], "smart_uv": True, "quad": True}
            rec_r = run_stage(pd, "retopo", retopo_req, client, downloader=dl, sleep=0)
            self.assertEqual(rec_r["status"], "completed")

            chained = chain_input("rig_check", rec_r)
            rec_c = run_stage(pd, "rig_check", {"input": chained["input"]}, client, downloader=dl, sleep=0)
            self.assertTrue(rec_c.get("riggable"))

            chained = chain_input("rig", rec_r)
            rec_rig = run_stage(pd, "rig", {"model": "tripo-3d-rigging", "input": chained["input"], "spec": "mixamo"}, client, downloader=dl, sleep=0)
            self.assertEqual(rec_rig["status"], "completed")

            chained = chain_input("animate", rec_rig)
            self.assertEqual(chained["input"], rec_rig["task_id"])
            rec_a = run_stage(pd, "animate", {"input": chained["input"], "animation": "preset:walk", "animate_in_place": True}, client, downloader=dl, sleep=0)
            self.assertEqual(rec_a["status"], "completed")
            self.assertEqual(fake.submits[-1]["model"], "tripo-3d-animation")
            self.assertEqual(fake.submits[-1]["input"], rec_rig["task_id"])
            self.assertEqual(len(fake.submits), 5)
            est = estimate_pipeline(default_plan())
            self.assertGreater(est["estimate_total"], 0)


if __name__ == "__main__":
    unittest.main()
