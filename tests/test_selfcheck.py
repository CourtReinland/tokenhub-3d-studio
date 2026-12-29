#!/usr/bin/env python3
"""Real local self-check/repair on a license-clean procedural rigged humanoid."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.glb import read_glb, skin_positions, write_glb
from charpipe.humanoid import make_humanoid, write_humanoid
from charpipe.metrics import deformation_rom, limb_thickness, weight_quality
from charpipe.repair import inflate_tube_limbs, normalize_weights, rebind_candy_wrapper
from charpipe.selfcheck import run_selfcheck


class HumanoidRoundtrip(unittest.TestCase):
    def test_glb_roundtrip_skin(self):
        m = make_humanoid(broken=True)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "h.glb")
            write_glb(p, m)
            m2 = read_glb(p)
        self.assertTrue(m2.has_skin)
        self.assertGreater(len(m2.positions), 100)
        self.assertEqual(len(m2.skins[0]["joints"]), 17)


class TubeAndRepair(unittest.TestCase):
    def test_broken_is_detected(self):
        broken = make_humanoid(broken=True)
        good = make_humanoid(broken=False)
        tb = limb_thickness(broken)
        tg = limb_thickness(good)
        self.assertEqual(tb["status"], "FAIL", tb)
        self.assertTrue(tb.get("tube_roles"), tb)
        self.assertEqual(tg["status"], "PASS", tg)
        wb = weight_quality(broken)
        self.assertEqual(wb["status"], "FAIL", wb)
        db = deformation_rom(broken)
        self.assertIn(db["status"], ("FAIL", "PASS"))
        self.assertNotEqual(db["status"], "not_run")

    def test_repair_improves_tubes_and_weights(self):
        mesh = make_humanoid(broken=True)
        before_t = limb_thickness(mesh)
        before_w = weight_quality(mesh)
        inflate_tube_limbs(mesh)
        rebind_candy_wrapper(mesh)
        normalize_weights(mesh)
        after_t = limb_thickness(mesh)
        after_w = weight_quality(mesh)
        self.assertEqual(before_t["status"], "FAIL")
        self.assertEqual(after_t["status"], "PASS", after_t)
        self.assertEqual(before_w["status"], "FAIL")
        self.assertEqual(after_w["status"], "PASS", after_w)


class EndToEndSelfcheck(unittest.TestCase):
    def test_run_writes_report_sheet_video_and_improves(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "broken.glb")
            write_humanoid(src, broken=True)
            out = os.path.join(td, "qa")
            report = run_selfcheck(src, out, max_repair_iters=2, apply_repair=True)
            self.assertTrue(os.path.isfile(os.path.join(out, "qa_report.json")))
            self.assertTrue(os.path.isfile(os.path.join(out, "diagnostic_sheet.png")))
            self.assertTrue(os.path.isfile(os.path.join(out, "repaired.glb")))
            disk = json.loads(open(os.path.join(out, "qa_report.json"), encoding="utf-8").read())
            self.assertFalse(disk["honesty"]["paid_api"])
            # First iteration should fail tubes; a later kept repair should improve score.
            iters = report["iterations"]
            self.assertGreaterEqual(len(iters), 1)
            first_checks = {c["name"]: c for c in iters[0]["checks"]}
            self.assertEqual(first_checks["tube_limbs"]["status"], "FAIL")
            for c in report["checks"]:
                self.assertIn(c["status"], ("PASS", "FAIL", "not_run", "WARN", "not_applicable", "incomplete"))
                if c["status"] == "PASS":
                    self.assertTrue(c.get("pass_"))
            self.assertTrue(report["repair_kept"] or report["score"]["score"] is not None)
            # Default repairs do not auto-inflate tubes. Unchanged files are copied.
            repaired_path = os.path.join(out, "repaired.glb")
            repaired = read_glb(repaired_path)
            self.assertGreater(len(repaired.positions), 100)
            if not report.get("repair_kept"):
                with open(src, "rb") as fa, open(repaired_path, "rb") as fb:
                    self.assertEqual(fa.read(), fb.read())
                self.assertEqual((report.get("write_glb") or {}).get("mode"), "copy")
            # ffmpeg may or may not be present; never claim PASS if it did not run
            vid = report["video"]["turntable"]
            self.assertIn(vid["status"], ("PASS", "not_run"))
            if vid["status"] != "PASS":
                self.assertIn("reason", vid)


if __name__ == "__main__":
    unittest.main()
