#!/usr/bin/env python3
"""Workbench interface, recipe resume, namespaced reference-rig loader."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.bones import is_helper_bone, map_bones
from charpipe.glb import read_glb, write_glb
from charpipe.mesh_parts import classify_part, deform_mesh, detect_length_unit
from charpipe.metrics import deformation_rom
from charpipe.recipe import default_recipe, run_recipe
from charpipe.ref_fixture import make_namespaced_rig, write_namespaced_rig
from charpipe.tools.registry import doctor, get_tool


class BoneMapping(unittest.TestCase):
    def test_mixamo_and_namespaced_and_helpers(self):
        names = [
            "mixamorig:Hips", "mixamorig:LeftArm", "mixamorig:LeftForeArm",
            "L_arm_1_joint", "L_arm_2_joint", "M_spine_1_joint", "M_spine_7_joint",
            "L_arm_1_scale_joint", "L_arm_1_stretchRig_twist_3_joint", "L_arm_1_psd_12_joint",
        ]
        self.assertTrue(is_helper_bone("L_arm_1_scale_joint"))
        self.assertTrue(is_helper_bone("L_arm_1_stretchRig_twist_3_joint"))
        self.assertTrue(is_helper_bone("L_arm_1_psd_12_joint"))
        roles = map_bones(names)
        self.assertEqual(names[roles["hips"]], "mixamorig:Hips")
        self.assertEqual(names[roles["upperarm.L"]], "mixamorig:LeftArm")
        # namespaced pattern should still bind unused roles
        names2 = [
            "M_spine_1_joint", "M_spine_2_joint", "M_spine_4_joint", "M_spine_6_joint", "M_spine_7_joint",
            "L_arm_1_joint", "L_arm_2_joint", "R_arm_1_joint", "R_arm_2_joint",
            "L_leg_1_joint", "L_leg_2_joint", "R_leg_1_joint", "R_leg_2_joint",
            "M_spine_2_scale_joint", "L_arm_1_psd_0_joint",
        ]
        r2 = map_bones(names2)
        self.assertEqual(names2[r2["upperarm.L"]], "L_arm_1_joint")
        self.assertEqual(names2[r2["forearm.L"]], "L_arm_2_joint")
        self.assertEqual(names2[r2["hips"]], "M_spine_1_joint")
        self.assertEqual(names2[r2["head"]], "M_spine_7_joint")
        self.assertNotIn(r2["upperarm.L"], [i for i, n in enumerate(names2) if is_helper_bone(n)])

    def test_user_map_file_overrides(self):
        names = ["foo_L_upper", "foo_L_lower", "hips"]
        roles = map_bones(names, {"upperarm.L": "foo_L_upper", "forearm.L": "foo_L_lower", "hips": "hips"})
        self.assertEqual(roles["upperarm.L"], 0)
        self.assertEqual(roles["forearm.L"], 1)


class ReferenceRigLoader(unittest.TestCase):
    def test_multi_mesh_cm_scale_and_body_only(self):
        mesh = make_namespaced_rig(scale_cm=True, extra_helpers=40)
        kinds = {p["kind"] for p in mesh.primitives}
        self.assertTrue({"body", "clothes", "hair", "eyes", "teeth", "accessory"} <= kinds)
        self.assertGreater(len(mesh.nodes), 50)
        unit = detect_length_unit(mesh)
        self.assertEqual(unit["unit"], "cm")
        body = deform_mesh(mesh)
        self.assertEqual(classify_part(body.primitives[0]["name"]), "body")
        self.assertLess(len(body.positions), len(mesh.positions))
        names = [n.get("name") for n in mesh.nodes]
        roles = map_bones(names)
        self.assertIn("upperarm.L", roles)
        self.assertIn("thigh.L", roles)
        rom = deformation_rom(mesh)
        self.assertIn(rom["status"], ("PASS", "FAIL"))
        self.assertNotEqual(rom["status"], "not_run")
        self.assertIn("arm.L", rom.get("regions") or {})
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "ns.glb")
            write_glb(p, mesh)
            m2 = read_glb(p)
        kinds2 = {p["kind"] for p in m2.primitives}
        self.assertIn("body", kinds2)
        self.assertIn("accessory", kinds2)
        self.assertEqual(detect_length_unit(m2)["unit"], "cm")

    def test_vrm_tripo_accurig_aliases(self):
        names = [
            "J_Bip_C_Hips", "J_Bip_L_UpperArm", "J_Bip_L_LowerArm",
            "CC_Base_R_Upperarm", "CC_Base_R_Forearm", "mixamorig:LeftUpLeg",
            "leftUpperLeg", "leftLowerLeg", "rightUpperArm",
        ]
        roles = map_bones(names)
        self.assertIn("hips", roles)
        self.assertIn("upperarm.L", roles)
        self.assertIn("forearm.L", roles)
        self.assertIn("upperarm.R", roles)
        self.assertIn("thigh.L", roles)
        vrm_names = ["hips", "leftUpperLeg", "leftLowerLeg", "leftUpperArm", "leftLowerArm"]
        vrm = map_bones(vrm_names)
        self.assertEqual(vrm_names[vrm["thigh.L"]], "leftUpperLeg")
        self.assertEqual(vrm_names[vrm["shin.L"]], "leftLowerLeg")
        self.assertEqual(vrm_names[vrm["upperarm.L"]], "leftUpperArm")


class DoctorAndRecipe(unittest.TestCase):
    def test_doctor_lists_common_interface(self):
        d = doctor()
        ids = {t["id"] for t in d["tools"]}
        self.assertIn("local.selfcheck", ids)
        self.assertIn("angelo.lite.check", ids)
        self.assertIn("tokenhub.generate", ids)
        for t in d["tools"]:
            self.assertIn("capabilities", t)
            self.assertIn("available", t)
            self.assertIn("cost", t)
            self.assertIn("where", t)
            self.assertIn("license", t)
        self.assertTrue(d["safety"]["reference_models_never_leave_the_machine"])

    def test_recipe_resumes_and_skips_unpaid(self):
        rec = default_recipe()
        self.assertTrue(rec["steps"])
        with tempfile.TemporaryDirectory() as td:
            from charpipe.humanoid import write_humanoid
            glb = os.path.join(td, "h.glb")
            write_humanoid(glb, broken=True)
            proj = os.path.join(td, "proj")
            os.makedirs(os.path.join(proj, "qa"), exist_ok=True)
            state = run_recipe(proj, rec, ctx={"glb": glb, "out_dir": os.path.join(proj, "qa")}, resume=False)
            self.assertEqual(state["status"], "completed")
            steps = state["steps"]
            # TokenHub without a key is not_run, not a crash
            self.assertEqual(steps["generate"]["status"], "not_run")
            self.assertIn(steps["selfcheck"]["status"], ("PASS", "FAIL", "not_run"))
            # resume skips completed/not_run? we skip PASS/completed/skipped only.
            # not_run will retry — that's ok. Force a completed step:
            state["steps"]["generate"]["status"] = "completed"
            from charpipe.recipe import save_run
            save_run(proj, state)
            state2 = run_recipe(proj, rec, ctx={"glb": glb, "out_dir": os.path.join(proj, "qa")}, resume=True)
            self.assertEqual(state2["steps"]["generate"]["status"], "completed")

    def test_get_tool_angelo_lite(self):
        t = get_tool("angelo.lite.check")
        self.assertIsNotNone(t)
        self.assertEqual(t.spec.cost, "none")
        self.assertEqual(t.spec.where, "local")


if __name__ == "__main__":
    unittest.main()
