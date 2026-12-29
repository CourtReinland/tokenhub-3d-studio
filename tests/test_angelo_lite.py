#!/usr/bin/env python3
"""Live Angelo Lite calls when the official binary is installed; otherwise not_run."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.humanoid import write_humanoid
from charpipe.tools.angelo import find_angelo_lite, lite_version, run_lite
from charpipe.tools.registry import get_tool


class AngeloLiteLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin = find_angelo_lite()
        cls.ver = lite_version() if cls.bin else {}

    def test_detects_install_or_honest_not_run(self):
        t = get_tool("angelo.lite.check")
        avail = t.available()
        if not self.bin:
            self.assertFalse(avail["available"])
            self.assertIn("angelo-lite not found", avail["reason"])
            rec = t.run({"glb": "/tmp/nope.glb"}, {})
            self.assertEqual(rec["status"], "not_run")
            return
        self.assertTrue(avail["available"])
        self.assertEqual(self.ver.get("version"), "4.0.1")
        self.assertEqual(self.ver.get("json", {}).get("name"), "angelo-lite")

    def test_documented_commands_on_procedural_glb(self):
        if not self.bin:
            self.skipTest("angelo-lite not installed")
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "h.glb")
            write_humanoid(src, broken=True)
            ins = run_lite(["inspect", src])
            self.assertTrue(ins["ok"], ins)
            self.assertEqual(ins["json"]["format"], "glb")
            self.assertGreater(ins["json"]["skins"][0]["joints"], 0)

            chk = get_tool("angelo.lite.check").run({"glb": src}, {"out_dir": td})
            # Documented: exit 2 = asset issues found. Still a successful invocation.
            self.assertIn(chk["returncode"], (0, 2), chk)
            self.assertTrue(chk.get("json") or chk.get("stdout"))

            fx = get_tool("angelo.lite.fix").run({"glb": src, "out": os.path.join(td, "fixed.glb")}, {"out_dir": td})
            self.assertTrue(fx["ok"], fx)
            self.assertTrue(os.path.isfile(fx["glb"]))

            opt = get_tool("angelo.lite.optimize").run(
                {"glb": src, "out": os.path.join(td, "lod.glb"), "ratio": "0.5"}, {"out_dir": td}
            )
            self.assertTrue(opt["ok"], opt)
            self.assertTrue(os.path.isfile(opt["glb"]))

            shot = get_tool("angelo.lite.shot").run(
                {"glb": src, "out": os.path.join(td, "sheet.png")}, {"out_dir": td}
            )
            self.assertTrue(shot["ok"], shot)
            self.assertTrue(os.path.isfile(shot["png"]))


if __name__ == "__main__":
    unittest.main()
