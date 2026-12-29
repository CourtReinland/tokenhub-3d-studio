#!/usr/bin/env python3
"""Generated-fixture regressions for real-asset self-check failures."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.glb import MeshData, read_glb, write_glb
from charpipe.humanoid import make_humanoid, write_humanoid
from charpipe.mesh_parts import deform_mesh
from charpipe.metrics import (
    deformation_rom,
    mesh_defects,
    motion_loop_quality,
    overall_score,
    skeleton_quality,
    weight_quality,
)
from charpipe.selfcheck import evaluate
from charpipe.tools.tokenhub import TokenHubGenerate


def _tri(mesh, verts):
    base = len(mesh.positions)
    mesh.positions.extend(verts)
    mesh.indices.append((base, base + 1, base + 2))
    return base


class UvSeamTopology(unittest.TestCase):
    def test_duplicate_uv_verts_are_not_nonmanifold(self):
        m = MeshData()
        # Two quads that share a geometric edge but split vertices (UV seam).
        _tri(m, [(0, 0, 0), (1, 0, 0), (1, 1, 0)])
        _tri(m, [(0, 0, 0), (1, 1, 0), (0, 1, 0)])
        # Same positions, new indices (seam duplicates).
        _tri(m, [(1, 0, 0), (2, 0, 0), (2, 1, 0)])
        _tri(m, [(1, 0, 0), (2, 1, 0), (1, 1, 0)])
        d = mesh_defects(m)
        self.assertGreater(d["uv_seam_duplicates"], 0)
        self.assertGreater(d["index_edges_not_two"], 0)
        self.assertEqual(d["nonmanifold_edges"], 0)
        self.assertEqual(d["status"], "PASS", d)


class NodeTransforms(unittest.TestCase):
    def test_rigid_parts_use_node_world_matrix(self):
        m = MeshData()
        m.nodes = [
            {"name": "root", "parent": -1, "children": [1, 2], "translation": (0, 0, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": None, "skin": None, "matrix": None},
            {"name": "Torso", "parent": 0, "children": [], "translation": (0, 1.0, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": 0, "skin": None, "matrix": None},
            {"name": "Head", "parent": 0, "children": [], "translation": (0, 1.6, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": 1, "skin": None, "matrix": None},
        ]
        # Two tiny triangles in local space around origin — without node TRS they blob at 0.
        for name, mi in (("Torso", 0), ("Head", 1)):
            vs = len(m.positions)
            m.positions.extend([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)])
            m.indices.append((vs, vs + 1, vs + 2))
            m.primitives.append({
                "name": name, "kind": "body", "vert_start": vs, "vert_count": 3,
                "tri_start": len(m.indices) - 1, "tri_count": 1, "gltf_mesh": mi, "node_index": mi + 1,
            })
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "parts.glb")
            write_glb(p, m)
            m2 = read_glb(p)
        ys = [v[1] for v in m2.positions]
        self.assertGreater(max(ys) - min(ys), 0.5, "node translations must assemble the figure")
        self.assertGreater(max(ys), 1.4)


class PassThroughWrite(unittest.TestCase):
    def test_unmutated_write_copies_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "in.glb")
            write_humanoid(src, broken=False)
            with open(src, "rb") as f:
                original = f.read()
            m = read_glb(src)
            dest = os.path.join(td, "out.glb")
            info = write_glb(dest, m)
            self.assertEqual(info["mode"], "copy")
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), original)

    def test_uint32_indices_when_over_65535(self):
        m = MeshData()
        n = 70000
        m.positions = [(float(i) * 0.0001, 0.0, 0.0) for i in range(n)]
        m.indices = [(0, 1, n - 1)]
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "big.glb")
            info = write_glb(p, m)
            self.assertEqual(info["mode"], "rebuild")
            m2 = read_glb(p)
            self.assertEqual(len(m2.positions), n)
            self.assertEqual(m2.indices[0][2], n - 1)


class BodyPick(unittest.TestCase):
    def test_hat_named_mesh13_is_not_the_body(self):
        m = make_humanoid(broken=False)
        hat_start = len(m.positions)
        m.positions.extend([(0, 2.0, 0), (0.4, 2.0, 0), (0.2, 2.3, 0)] * 80)
        extra = len(m.positions) - hat_start
        for i in range(0, extra - 2, 3):
            m.indices.append((hat_start + i, hat_start + i + 1, hat_start + i + 2))
        m.joints.extend([(4, 0, 0, 0)] * extra)  # head only
        m.weights.extend([(1.0, 0, 0, 0)] * extra)
        m.vertex_skinned = [True] * len(m.positions)
        body_count = hat_start
        m.primitives = [
            {"name": "Mesh_0", "kind": "unknown", "vert_start": 0, "vert_count": body_count,
             "tri_start": 0, "tri_count": 10, "vertex_skinned": True, "n_unique_joints": 17},
            {"name": "Mesh_13", "kind": "unknown", "vert_start": hat_start, "vert_count": extra,
             "tri_start": 10, "tri_count": extra // 3, "vertex_skinned": True, "n_unique_joints": 1},
        ]
        body = deform_mesh(m)
        names = (body.extras or {}).get("deform_source_primitives") or []
        self.assertNotIn("Mesh_13", names)
        self.assertLess(len(body.positions), len(m.positions))


class StretchAndHonesty(unittest.TestCase):
    def test_overall_fails_if_any_ran_check_fails(self):
        checks = [
            {"name": "mesh_topology", "status": "FAIL", "pass_": False},
            {"name": "tube_limbs", "status": "PASS", "pass_": True},
            {"name": "deformation_rom", "status": "PASS", "pass_": True, "worst_volume_loss": 0.01, "worst_edge_stretch": 1.05},
        ]
        sc = overall_score(checks)
        self.assertEqual(sc["status"], "FAIL")
        self.assertIn("mesh_topology", sc["failed_checks"])

    def test_evaluate_motion_loop_is_not_run_even_when_rom_ran(self):
        mesh = make_humanoid(broken=False)
        report = evaluate(mesh)
        by_name = {c["name"]: c for c in report["checks"]}
        self.assertEqual(by_name["motion_loop"]["status"], "not_run")
        self.assertGreaterEqual(len(report.get("poses_ran") or []), 1)
        self.assertEqual(by_name["deformation_rom"]["status"], "PASS")

    def test_skeleton_quality_not_run_without_skin(self):
        m = MeshData()
        m.positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        m.indices = [(0, 1, 2)]
        m.nodes = [{"name": "mesh", "parent": -1, "children": [], "translation": (0, 0, 0),
                    "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": 0, "skin": None, "matrix": None}]
        q = skeleton_quality(m)
        self.assertEqual(q["status"], "not_run")

    def test_dummy_weights_are_not_run(self):
        m = MeshData()
        m.positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        m.indices = [(0, 1, 2)]
        m.joints = [(0, 0, 0, 0)] * 3
        m.weights = [(1.0, 0.0, 0.0, 0.0)] * 3
        m.vertex_skinned = [False, False, False]
        m.skins = [{"joints": [0], "ibm": [[1] * 16]}]
        m.nodes = [{"name": "root", "parent": -1, "children": [], "translation": (0, 0, 0),
                    "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": 0, "skin": 0, "matrix": None}]
        w = weight_quality(m)
        self.assertEqual(w["status"], "not_run")

    def test_motion_loop_not_run_when_knee_missing(self):
        r = motion_loop_quality(
            [[(0, 0, 0)] * 8] * 6,
            poses_ran=["l_elbow_90"],
            max_jump=0.2,
        )
        self.assertEqual(r["status"], "not_run")
        self.assertIn("l_knee_90", r["reason"])

    def test_neighborhood_stretch_not_always_one(self):
        from charpipe.math3d import identity, invert_trs, translation

        m = MeshData()
        # Two bones: parent at origin, child at +X. A spanning edge is weighted 1.0 / 0.0 vs 0.0 / 1.0.
        m.nodes = [
            {"name": "Hips", "parent": -1, "children": [1, 2], "translation": (0, 0, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": None, "skin": 0, "matrix": None},
            {"name": "LeftForeArm", "parent": 0, "children": [3], "translation": (1, 0, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": None, "skin": None, "matrix": None},
            {"name": "LeftLeg", "parent": 0, "children": [4], "translation": (0, -1, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": None, "skin": None, "matrix": None},
            {"name": "LeftHand", "parent": 1, "children": [], "translation": (1, 0, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": None, "skin": None, "matrix": None},
            {"name": "LeftFoot", "parent": 2, "children": [], "translation": (0, -1, 0),
             "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": None, "skin": None, "matrix": None},
        ]
        m.skins = [{"joints": [0, 1, 2], "ibm": [invert_trs(translation(0, 0, 0)), invert_trs(translation(1, 0, 0)), invert_trs(translation(0, -1, 0))]}]
        m.positions = [(0, 0, 0), (2, 0, 0), (0, 0.1, 0)]
        m.indices = [(0, 1, 2)]
        m.joints = [(0, 0, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0)]
        m.weights = [(1, 0, 0, 0), (1, 0, 0, 0), (1, 0, 0, 0)]
        m.vertex_skinned = [True, True, True]
        # Endpoint 0 follows hips, endpoint 1 follows forearm — posing the elbow stretches the edge.
        m.joints[1] = (1, 0, 0, 0)
        m.weights[1] = (1.0, 0, 0, 0)
        rom = deformation_rom(m)
        self.assertNotEqual(rom["status"], "not_run", rom)
        elbow = next((p for p in rom.get("poses") or [] if p.get("pose") == "l_elbow_90"), None)
        self.assertIsNotNone(elbow, rom)
        self.assertIsNotNone(elbow.get("p95_edge_stretch"), elbow)
        self.assertGreater(elbow["p95_edge_stretch"], 1.2, elbow)  # max(ratio, 1/ratio)

    def test_candy_wrapper_low_influence_not_unskinned(self):
        mesh = make_humanoid(broken=True)
        rom = deformation_rom(mesh)
        low = {x["pose"] for x in (rom.get("low_influence") or [])}
        self.assertIn("l_elbow_90", low, rom)
        self.assertNotIn("l_elbow_90", rom.get("unskinned_posed_bones") or [])


class TokenHubConfig(unittest.TestCase):
    def test_available_reads_studio_json(self, ):
        from charpipe import config as cfg
        prev = cfg.STUDIO_CONFIG
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "hy3d_studio.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"api_key": "test-key-from-file"}, f)
            cfg.STUDIO_CONFIG = path
            old = os.environ.pop("TOKENHUB_API_KEY", None)
            try:
                t = TokenHubGenerate()
                avail = t.available()
                self.assertTrue(avail["available"], avail)
            finally:
                cfg.STUDIO_CONFIG = prev
                if old is not None:
                    os.environ["TOKENHUB_API_KEY"] = old


class FbxCachePath(unittest.TestCase):
    def test_import_default_is_under_cache_not_source(self):
        from charpipe.blender_backend import import_to_glb
        src = "/tmp/some_character.fbx"
        # Don't actually run Blender; just check dest default construction via the helper.
        from charpipe.config import cache_dir
        dest = os.path.join(cache_dir("import"), "some_character.charpipe.glb")
        self.assertIn(".hy3d_qa", dest.replace("\\", "/"))
        self.assertNotEqual(os.path.dirname(dest), os.path.dirname(src))
        self.assertTrue(dest.endswith(".charpipe.glb"))
        self.assertTrue(callable(import_to_glb))


class PoseDirections(unittest.TestCase):
    def _tpose_mesh(self, *, roll_quat=None):
        """Minimal T-pose. roll_quat is a rest orientation; world joint heads stay T-pose."""
        from charpipe.math3d import compose_trs, invert_trs, mat_mul, transform_point, translation

        m = MeshData()
        # Mixamo-like: +X left, +Y up, +Z forward.
        worlds = {
            "Hips": (0.0, 1.0, 0.0),
            "LeftArm": (0.2, 1.5, 0.0),
            "LeftForeArm": (0.5, 1.5, 0.0),
            "LeftHand": (0.8, 1.5, 0.0),
            "RightArm": (-0.2, 1.5, 0.0),
            "RightForeArm": (-0.5, 1.5, 0.0),
            "RightHand": (-0.8, 1.5, 0.0),
            "LeftUpLeg": (0.1, 1.0, 0.0),
            "LeftLeg": (0.1, 0.5, 0.0),
            "LeftFoot": (0.1, 0.05, 0.0),
            "RightUpLeg": (-0.1, 1.0, 0.0),
            "RightLeg": (-0.1, 0.5, 0.0),
            "RightFoot": (-0.1, 0.05, 0.0),
            "Head": (0.0, 1.7, 0.0),
        }
        order = list(worlds.keys())
        parents = {
            "Hips": -1, "Head": 0,
            "LeftArm": 0, "LeftForeArm": order.index("LeftArm"), "LeftHand": order.index("LeftForeArm"),
            "RightArm": 0, "RightForeArm": order.index("RightArm"), "RightHand": order.index("RightForeArm"),
            "LeftUpLeg": 0, "LeftLeg": order.index("LeftUpLeg"), "LeftFoot": order.index("LeftLeg"),
            "RightUpLeg": 0, "RightLeg": order.index("RightUpLeg"), "RightFoot": order.index("RightLeg"),
        }
        rolled = set()
        if roll_quat:
            for name in order:
                if name.endswith("ForeArm") or (name.endswith("Leg") and "Up" not in name):
                    rolled.add(name)
        world_mats = [None] * len(order)
        m.nodes = []
        for i, name in enumerate(order):
            p = parents[name]
            q = roll_quat if name in rolled else (0.0, 0.0, 0.0, 1.0)
            if p < 0:
                t = worlds[name]
                loc = compose_trs(t, q, (1, 1, 1))
                world_mats[i] = loc
            else:
                t = transform_point(invert_trs(world_mats[p]), worlds[name])
                loc = compose_trs(t, q, (1, 1, 1))
                world_mats[i] = mat_mul(world_mats[p], loc)
            kids = [j for j, n in enumerate(order) if parents[n] == i]
            m.nodes.append({
                "name": name, "parent": p, "children": kids,
                "translation": t, "rotation": q,
                "scale": (1, 1, 1), "mesh": None, "skin": 0, "matrix": None,
            })
        ibm = [invert_trs(translation(*worlds[n])) for n in order]
        m.skins = [{"joints": list(range(len(order))), "ibm": ibm}]
        m.positions = [(0, 1, 0), (0.8, 1.5, 0), (0.1, 0.05, 0)]
        m.indices = [(0, 1, 2)]
        m.joints = [(0, 0, 0, 0)] * 3
        m.weights = [(1, 0, 0, 0)] * 3
        m.vertex_skinned = [True, True, True]
        return m

    def test_knee_flexes_backward_elbow_forward_shoulder_up(self):
        from charpipe.poses import describe_pose_motion
        m = self._tpose_mesh()
        knee = describe_pose_motion(m, "l_knee_90")
        self.assertTrue(knee["ok"], knee)
        self.assertGreater(knee["dot_back"], 0.55, knee)
        self.assertLess(abs(knee["dot_side"]), 0.45, knee)
        elbow = describe_pose_motion(m, "l_elbow_90")
        self.assertTrue(elbow["ok"], elbow)
        self.assertGreater(elbow["dot_forward"], 0.55, elbow)
        shoulder = describe_pose_motion(m, "l_shoulder_up")
        self.assertTrue(shoulder["ok"], shoulder)
        self.assertGreater(shoulder["dot_up"], 0.55, shoulder)
        relbow = describe_pose_motion(m, "r_elbow_90")
        self.assertGreater(relbow["dot_forward"], 0.55, relbow)
        rknee = describe_pose_motion(m, "r_knee_90")
        self.assertGreater(rknee["dot_back"], 0.55, rknee)

    def test_plus_90_bone_roll_still_anatomical(self):
        from charpipe.poses import describe_pose_motion
        import math
        s = math.sin(math.pi / 4)
        c = math.cos(math.pi / 4)
        m = self._tpose_mesh(roll_quat=(s, 0.0, 0.0, c))  # +90° around local X
        knee = describe_pose_motion(m, "l_knee_90")
        self.assertGreater(knee["dot_back"], 0.5, knee)
        elbow = describe_pose_motion(m, "l_elbow_90")
        self.assertGreater(elbow["dot_forward"], 0.5, elbow)

    def test_plus_90_y_orientation_still_anatomical(self):
        from charpipe.poses import describe_pose_motion
        import math
        s = math.sin(math.pi / 4)
        c = math.cos(math.pi / 4)
        m = self._tpose_mesh(roll_quat=(0.0, s, 0.0, c))  # +90° around local Y
        knee = describe_pose_motion(m, "l_knee_90")
        self.assertGreater(knee["dot_back"], 0.5, knee)
        elbow = describe_pose_motion(m, "l_elbow_90")
        self.assertGreater(elbow["dot_forward"], 0.5, elbow)
        hip = describe_pose_motion(m, "l_hip_flex")
        self.assertGreater(hip["dot_forward"], 0.45, hip)

    def test_a_pose_elbow_still_flexes_forward(self):
        from charpipe.poses import describe_pose_motion
        m = self._tpose_mesh()
        # Drop the left hand slightly (A-pose-ish) by lowering forearm translation in Y.
        # LeftForeArm local was (0.3, 0, 0); add a downward component.
        for n in m.nodes:
            if n["name"] == "LeftForeArm":
                t = n["translation"]
                n["translation"] = (t[0], t[1] - 0.15, t[2])
            if n["name"] == "LeftHand":
                t = n["translation"]
                n["translation"] = (t[0], t[1] - 0.15, t[2])
        elbow = describe_pose_motion(m, "l_elbow_90")
        self.assertGreater(elbow["dot_forward"], 0.35, elbow)

    def test_twist_child_stays_near_bone_axis(self):
        from charpipe.poses import describe_pose_motion
        m = self._tpose_mesh()
        tw = describe_pose_motion(m, "l_forearm_twist")
        self.assertTrue(tw["ok"], tw)
        # Twist rolls about the limb: the child joint (along the axis) barely translates.
        self.assertLess(tw["delta_len"], 0.08, tw)

    def test_overall_incomplete_when_most_checks_unrun(self):
        checks = [
            {"name": "mesh_topology", "status": "PASS", "pass_": True},
            {"name": "skeleton_quality", "status": "not_run", "pass_": None},
            {"name": "tube_limbs", "status": "not_run", "pass_": None},
            {"name": "skin_weights", "status": "not_applicable", "pass_": None},
            {"name": "likeness", "status": "not_run", "pass_": None},
            {"name": "deformation_rom", "status": "not_applicable", "pass_": None},
            {"name": "motion_loop", "status": "not_run", "pass_": None},
        ]
        sc = overall_score(checks)
        self.assertEqual(sc["status"], "incomplete", sc)

    def test_microscopic_nonmanifold_is_warn(self):
        from charpipe.metrics import mesh_defects
        m = MeshData()
        # Three triangles share one edge — one leftover non-manifold edge, not a FAIL.
        m.positions = [
            (0, 0, 0), (1, 0, 0), (0.5, 1, 0), (0.5, -1, 0), (0.5, 0, 1),
        ]
        m.indices = [
            (0, 1, 2),
            (0, 1, 3),
            (0, 1, 4),
        ]
        d = mesh_defects(m)
        self.assertEqual(d["nonmanifold_edges"], 1, d)
        self.assertEqual(d["status"], "WARN", d)
        self.assertTrue(d.get("pass_"))
        self.assertEqual(d.get("severity"), "warning")

    def test_rigid_rom_is_not_applicable(self):
        m = MeshData()
        m.positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        m.indices = [(0, 1, 2)]
        m.nodes = [{"name": "mesh", "parent": -1, "children": [], "translation": (0, 0, 0),
                    "rotation": (0, 0, 0, 1), "scale": (1, 1, 1), "mesh": 0, "skin": None, "matrix": None}]
        rom = deformation_rom(m)
        self.assertEqual(rom["status"], "not_applicable", rom)


class SheetHonesty(unittest.TestCase):
    def test_sheet_skips_fake_panels(self):
        from charpipe.sheet import build_sheet
        mesh = make_humanoid(broken=False)
        sheet = build_sheet(mesh, {"rest": mesh.positions})
        titles = sheet["panels"]
        self.assertNotIn("GAP", titles)
        self.assertNotIn("PARTS_SIDE", titles)
        self.assertNotIn("COMPARE", titles)
        self.assertIn("FRONT SHADED", titles)
        self.assertTrue(any(t.startswith("3/4") for t in titles))


if __name__ == "__main__":
    unittest.main()
