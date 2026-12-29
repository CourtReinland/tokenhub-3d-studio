#!/usr/bin/env python3
"""Mocked TokenHub generate → retopo → rig_check → rig → animate. No paid calls."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.client import TokenHubClient, TokenHubError, credits_from_query, extract_result_urls, request_json
from charpipe.pipeline import (
    PipelineError,
    default_plan,
    ensure_stage_handoff,
    estimate_pipeline,
    load_stage,
    previous_result,
    run_stage,
    spent_credits,
)
from charpipe.payloads import estimate_credits, usd_for_credits
from charpipe.projects import new_project
from charpipe.recipe import run_recipe
from charpipe.tools.tokenhub import TokenHubAnimate, TokenHubGenerate, TokenHubRetopo, TokenHubRig, TokenHubRigCheck


class FakeHub:
    def __init__(self, riggable=True, retopo_via_data=False):
        self.submits = []
        self.queries = []
        self.riggable = riggable
        self.retopo_via_data = retopo_via_data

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
                return {
                    "status": "completed",
                    "output": {"riggable": self.riggable, "rig_type": "biped"},
                    "credits_consumed": 0,
                }
            glb = f"https://example.invalid/{tid}.glb"
            credits = {
                "tripo-3d-3.1": 30,
                "tripo-3d-retopology": 35,
                "tripo-3d-rigging": 25,
                "tripo-3d-animation": 10,
            }.get(model, 3)
            if self.retopo_via_data and model == "tripo-3d-retopology":
                return {
                    "status": "completed",
                    "data": {"model_url": glb, "rendered_image_url": "https://example.invalid/p.png"},
                    "credits_consumed": credits,
                }
            return {
                "status": "completed",
                "output": {"model_url": glb, "rendered_image_url": "https://example.invalid/p.png"},
                "credits_consumed": credits,
            }
        raise RuntimeError(url)


def _dl(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(b"glb-bytes")
    return dest


PLANNED_CHAIN = (
    ("generate", {
        "model": "tripo-3d-3.1",
        "views": {
            "front": {"url": "https://example.invalid/front.png"},
            "back": {"url": "https://example.invalid/back.png"},
            "left": {"url": "https://example.invalid/left.png"},
        },
        "texture": True,
        "pbr": True,
        "texture_quality": "standard",
        "face_limit": 80000,
    }),
    ("retopo", {
        "model": "tripo-3d-retopology",
        "model_version": "v3.0",
        "smart_uv": True,
        "bake": True,
        "quad": False,
    }),
    ("rig_check", {"model": "tripo-3d-rigging-check"}),
    ("rig", {"model": "tripo-3d-rigging", "rig_type": "biped", "spec": "mixamo", "out_format": "glb"}),
    ("animate", {
        "model": "tripo-3d-animation",
        "animation": "preset:run",
        "animate_in_place": True,
        "out_format": "glb",
    }),
)


class SubmitRetryGuard(unittest.TestCase):
    def test_request_json_refuses_retry_on_non_idempotent(self):
        with self.assertRaises(TokenHubError):
            request_json("https://example.invalid/v1/api/3d/submit", {}, "k", retries=3, idempotent=False)


class ResultParse(unittest.TestCase):
    def test_retopo_data_object_model_url(self):
        items = extract_result_urls({
            "status": "completed",
            "data": {"model_url": "https://example.invalid/retopo.glb", "rendered_image_url": "https://example.invalid/p.png"},
            "credits_consumed": 35,
        })
        self.assertEqual(items[0]["url"], "https://example.invalid/retopo.glb")
        self.assertEqual(items[0]["type"], "glb")

    def test_hy_and_tripo_credits(self):
        self.assertEqual(credits_from_query({"result_credit_consumed": 100, "credits_consumed": 1}), 100)
        self.assertEqual(credits_from_query({"credits_consumed": 25}), 25)
        self.assertEqual(credits_from_query({"output": {"credits_consumed": 0}}), 0)


class MockChain(unittest.TestCase):
    def test_full_chain_persists_and_does_not_resubmit(self):
        fake = FakeHub()
        client = TokenHubClient("https://tokenhub-intl.tencentcloudmaas.com", "test-key", opener=fake.opener)
        with tempfile.TemporaryDirectory() as td:
            proj = new_project("mockchar", root=td)
            pd = proj["path"]
            recs = []
            for stage, req in PLANNED_CHAIN:
                req = ensure_stage_handoff(pd, stage, req)
                recs.append(run_stage(pd, stage, req, client, downloader=_dl, sleep=0))
            rec_g, rec_r, rec_c, rec_rig, rec_a = recs
            self.assertEqual(rec_g["status"], "completed")
            self.assertIsInstance(fake.submits[0]["inputs"], list)
            self.assertEqual(fake.submits[0]["face_limit"], 80000)
            self.assertTrue(fake.submits[0]["pbr"])
            self.assertEqual(fake.submits[1]["model"], "tripo-3d-retopology")
            self.assertTrue(fake.submits[1]["smart_uv"])
            self.assertTrue(fake.submits[1]["bake"])
            self.assertNotIn("quad", fake.submits[1])
            self.assertEqual(fake.submits[1]["input"], rec_g["files"][0]["url"])
            self.assertTrue(rec_c.get("riggable"))
            # rig must use retopo URL, not the empty rig_check URL
            prev_rig = previous_result(pd, "rig")
            self.assertEqual(prev_rig["stage"], "retopo")
            self.assertEqual(fake.submits[3]["input"], rec_r["files"][0]["url"])
            self.assertTrue(fake.submits[3]["input"].endswith(".glb"))
            self.assertEqual(fake.submits[3]["spec"], "mixamo")
            self.assertEqual(fake.submits[4]["input"], rec_rig["task_id"])
            self.assertEqual(fake.submits[4]["animation"], "preset:run")
            self.assertTrue(fake.submits[4]["animate_in_place"])
            self.assertEqual(spent_credits(pd), 30 + 35 + 0 + 25 + 10)

            rec2 = run_stage(pd, "generate", PLANNED_CHAIN[0][1], client, downloader=_dl, sleep=0)
            self.assertEqual(len(fake.submits), 5)
            self.assertIn("Already completed", rec2["message"])

            est = estimate_pipeline(default_plan())
            self.assertEqual(est["estimate_total"], 100)
            self.assertEqual(est["estimate_usd"], 1.0)

    def test_rig_refused_when_not_riggable(self):
        fake = FakeHub(riggable=False)
        client = TokenHubClient("https://tokenhub-intl.tencentcloudmaas.com", "test-key", opener=fake.opener)
        with tempfile.TemporaryDirectory() as td:
            proj = new_project("notrig", root=td)
            pd = proj["path"]
            for stage, req in PLANNED_CHAIN[:3]:
                req = ensure_stage_handoff(pd, stage, req)
                run_stage(pd, stage, req, client, downloader=_dl, sleep=0)
            self.assertFalse(load_stage(pd, "rig_check").get("riggable"))
            with self.assertRaises(PipelineError) as ctx:
                ensure_stage_handoff(pd, "rig", {"model": "tripo-3d-rigging"})
            self.assertIn("not riggable", str(ctx.exception))
            self.assertEqual(len(fake.submits), 3)

    def test_recipe_uses_same_handoff(self):
        fake = FakeHub(retopo_via_data=True)
        client = TokenHubClient("https://tokenhub-intl.tencentcloudmaas.com", "test-key", opener=fake.opener)
        with tempfile.TemporaryDirectory() as td:
            proj = new_project("recipechain", root=td)
            pd = proj["path"]
            ctx = {
                "client": client,
                "project_dir": pd,
                "allow_tokenhub": True,
                "out_dir": os.path.join(pd, "qa"),
                "downloader": _dl,
                "sleep": 0,
            }
            os.makedirs(ctx["out_dir"], exist_ok=True)
            tools = {
                "generate": TokenHubGenerate(),
                "retopo": TokenHubRetopo(),
                "rig_check": TokenHubRigCheck(),
                "rig": TokenHubRig(),
                "animate": TokenHubAnimate(),
            }
            for stage, req in PLANNED_CHAIN:
                rec = tools[stage].run({"req": req}, ctx)
                self.assertTrue(rec.get("ok"), rec)
            self.assertEqual(fake.submits[3]["input"], load_stage(pd, "retopo")["files"][0]["url"])
            self.assertEqual(fake.submits[4]["input"], load_stage(pd, "rig")["task_id"])

            fake.riggable = False
            # Re-run check as not-riggable by rewriting the stage and calling rig again
            rec_c = load_stage(pd, "rig_check")
            rec_c["riggable"] = False
            from charpipe.pipeline import save_stage
            save_stage(pd, rec_c)
            rec_rig = TokenHubRig().run({"req": {"model": "tripo-3d-rigging"}}, ctx)
            self.assertFalse(rec_rig.get("ok"))
            self.assertIn("not riggable", rec_rig.get("reason") or "")
            self.assertEqual(len(fake.submits), 5)

    def test_recipe_run_tokenhub_steps_chain(self):
        fake = FakeHub()
        client = TokenHubClient("https://tokenhub-intl.tencentcloudmaas.com", "test-key", opener=fake.opener)
        with tempfile.TemporaryDirectory() as td:
            proj = new_project("reciperun", root=td)
            pd = proj["path"]
            recipe = {
                "name": "paid-chain",
                "steps": [
                    {"id": "generate", "tool": "tokenhub.generate", "enabled": True, "opts": {"req": PLANNED_CHAIN[0][1]}},
                    {"id": "retopo", "tool": "tokenhub.retopo", "enabled": True, "needs": ["generate"], "opts": {"req": PLANNED_CHAIN[1][1]}},
                    {"id": "rig_check", "tool": "tokenhub.rig_check", "enabled": True, "needs": ["retopo"], "opts": {"req": PLANNED_CHAIN[2][1]}},
                    {"id": "rig", "tool": "tokenhub.rig", "enabled": True, "needs": ["rig_check"], "opts": {"req": PLANNED_CHAIN[3][1]}},
                    {"id": "animate", "tool": "tokenhub.animate", "enabled": True, "needs": ["rig"], "opts": {"req": PLANNED_CHAIN[4][1]}},
                ],
            }
            old_key = os.environ.get("TOKENHUB_API_KEY")
            os.environ["TOKENHUB_API_KEY"] = "test-key"
            try:
                state = run_recipe(
                    pd, recipe,
                    ctx={
                        "client": client,
                        "project_dir": pd,
                        "allow_tokenhub": True,
                        "out_dir": os.path.join(pd, "qa"),
                        "downloader": _dl,
                        "sleep": 0,
                    },
                    resume=False,
                )
            finally:
                if old_key is None:
                    os.environ.pop("TOKENHUB_API_KEY", None)
                else:
                    os.environ["TOKENHUB_API_KEY"] = old_key
            self.assertEqual(state["status"], "completed")
            self.assertEqual(state["steps"]["rig"]["status"], "completed")
            self.assertEqual(fake.submits[3]["input"], load_stage(pd, "retopo")["files"][0]["url"])
            self.assertEqual(fake.submits[4]["input"], load_stage(pd, "rig")["task_id"])


class Pricing(unittest.TestCase):
    def test_planned_chain_estimate(self):
        plan = [
            {"stage": "generate", "model": "tripo-3d-3.1", "req": PLANNED_CHAIN[0][1]},
            {"stage": "retopo", "model": "tripo-3d-retopology", "req": PLANNED_CHAIN[1][1]},
            {"stage": "rig_check", "model": "tripo-3d-rigging-check"},
            {"stage": "rig", "model": "tripo-3d-rigging"},
            {"stage": "animate", "model": "tripo-3d-animation", "req": {"animation": "preset:run"}},
        ]
        est = estimate_pipeline(plan)
        self.assertEqual(est["estimate_total"], 100)
        self.assertEqual(est["estimate_usd"], 1.0)
        self.assertEqual(est["usd_per_credit"]["tripo"], 0.01)
        self.assertEqual(est["usd_per_credit"]["hy3d"], 0.02)

    def test_option_prices(self):
        self.assertEqual(estimate_credits("tripo-3d-retopology", {"quad": True, "model_version": "v3.0"}), 40)
        self.assertEqual(estimate_credits("tripo-3d-animation", {"animations": ["preset:run", "preset:walk"]}), 20)
        self.assertEqual(estimate_credits("hy-3d-3.6", {
            "views": {"front": {"url": "https://e/f.png"}, "back": {"url": "https://e/b.png"}},
        }), 100)
        self.assertEqual(estimate_credits("hy-3d-express"), 25)
        self.assertEqual(usd_for_credits("hy-3d-3.6", 100), 2.0)

    def test_hy_rig_not_paired_with_tripo_animation(self):
        plan = default_plan("hy-3d-3.6", "hy-3d-retopology", "hy-3d-rigging")
        stages = [s["stage"] for s in plan]
        self.assertNotIn("animate", stages)
        self.assertNotIn("rig_check", stages)
        mixed = plan + [{"stage": "animate", "model": "tripo-3d-animation"}]
        est = estimate_pipeline(mixed)
        self.assertTrue(est["skipped"])
        self.assertEqual(est["skipped"][0]["stage"], "animate")
        self.assertNotIn("animate", [i["stage"] for i in est["items"]])

    def test_credit_cap_uses_live_spent_and_corrected_estimate(self):
        fake = FakeHub()
        client = TokenHubClient("https://tokenhub-intl.tencentcloudmaas.com", "test-key", opener=fake.opener)
        with tempfile.TemporaryDirectory() as td:
            proj = new_project("cap", root=td)
            pd = proj["path"]
            req = ensure_stage_handoff(pd, "generate", PLANNED_CHAIN[0][1])
            run_stage(pd, "generate", req, client, downloader=_dl, sleep=0, credit_cap=40)
            self.assertEqual(spent_credits(pd), 30)
            retopo_req = ensure_stage_handoff(pd, "retopo", PLANNED_CHAIN[1][1])
            with self.assertRaises(PipelineError) as ctx:
                run_stage(pd, "retopo", retopo_req, client, downloader=_dl, sleep=0, credit_cap=40, spent=0)
            self.assertIn("credit_cap", str(ctx.exception))
            self.assertEqual(len(fake.submits), 1)


if __name__ == "__main__":
    unittest.main()
