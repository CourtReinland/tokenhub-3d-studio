#!/usr/bin/env python3
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.pngutil import write_rgba
from charpipe.projects import add_image, likeness_pairs, new_project
from charpipe.puppet import image_to_puppet, ingest_pose_pack


class ProjectTests(unittest.TestCase):
    def test_project_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            meta = new_project("hero", root=td)
            self.assertTrue(os.path.isfile(os.path.join(meta["path"], "project.json")))
            png = os.path.join(td, "f.png")
            write_rgba(png, 4, 4, bytes([10, 20, 30, 255]) * 16)
            add_image(meta, "sources", "front", png)
            self.assertTrue(os.path.isfile(os.path.join(meta["path"], "sources", "front.png")))
            pairs = likeness_pairs(meta)
            self.assertTrue(pairs["front_2d"])


class PuppetTests(unittest.TestCase):
    def test_built_in_2p5d(self):
        with tempfile.TemporaryDirectory() as td:
            # opaque grey rectangle on black
            w, h = 64, 96
            px = bytearray(w * h * 4)
            for y in range(10, 90):
                for x in range(16, 48):
                    i = (y * w + x) * 4
                    px[i:i+4] = bytes((180, 160, 150, 255))
            src = os.path.join(td, "char.png")
            write_rgba(src, w, h, bytes(px))
            dest = os.path.join(td, "puppet")
            man = image_to_puppet(src, dest)
            self.assertEqual(man["source_kind"], "built_in_2p5d")
            self.assertIn("closed", man["poses"]["front"])
            self.assertTrue(os.path.isfile(os.path.join(dest, "manifest.json")))
            self.assertTrue(os.path.isfile(os.path.join(dest, "layer_head.png")))

    def test_ingest_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "pack")
            os.makedirs(src)
            p = os.path.join(src, "front_closed.png")
            write_rgba(p, 2, 2, bytes([255, 0, 0, 255]) * 4)
            open(os.path.join(src, "manifest.json"), "w").write(
                '{"poses": {"front": {"closed": "front_closed.png"}}, "head": {"cx": 1}}'
            )
            dest = os.path.join(td, "out")
            man = ingest_pose_pack(src, dest)
            self.assertEqual(man["source_kind"], "manifest")
            self.assertTrue(os.path.isfile(os.path.join(dest, "front_closed.png")))


if __name__ == "__main__":
    unittest.main()
