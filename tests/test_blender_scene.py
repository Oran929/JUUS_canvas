"""Integration checks with real, offline Blender and isolated temp projects."""
import base64
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from features import parametric, print_handoff, workshop


def box(width, depth, z0, z1):
    y = depth / 2
    return parametric._extrude([(-y, z0), (y, z0), (y, z1), (-y, z1)], width / 2)


@unittest.skipUnless(workshop._blender(), "本机未安装 Blender")
class BlenderSceneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="juu-scene-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_job(self, **job):
        (self.root / "job.json").write_text(json.dumps(job), encoding="utf-8")
        return workshop._run(self.root)

    def part(self, key):
        row = print_handoff._inspect(key, self.root / (key + ".stl"))[0]
        self.assertTrue(row["closed"], row)
        self.assertGreater(row["signedVolumeMm3"], 0)
        return row

    def test_spirit_cut_through_eye_folds(self):
        # The untriangulated cap through the eyes once produced 12 overlapping
        # edges in upper.stl despite a clean Blender topology report.
        for width, ear, gap, cut_z in ((80, 14, 24, 30), (120, 6, 32, 37.1)):
            with self.subTest(width=width):
                meta = self.run_job(width=width, earHeight=ear, eyeGap=gap, cutZ=cut_z)
                self.assertEqual([p["id"] for p in meta["parts"]], ["lower", "upper"])
                lower, upper = self.part("lower"), self.part("upper")
                self.assertAlmostEqual(lower["dimensions"][2], cut_z, places=3)
                self.assertAlmostEqual(lower["dimensions"][0], width, places=3)
                self.assertGreater(upper["dimensions"][2], ear)
                self.assertFalse((self.root / "body.stl").exists())

    def test_unsplit_spirit_and_reference_survive_reopening(self):
        image = self.root / "reference.png"
        image.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"))
        result = self.run_job(width=64, earHeight=12, eyeGap=20, reference=str(image))
        self.assertEqual([p["id"] for p in result["parts"]], ["body"])
        self.assertAlmostEqual(self.part("body")["dimensions"][0], 64, places=3)
        image.rename(self.root / "moved.png")
        check = """
import bpy
scene = bpy.context.scene
assert abs(scene.unit_settings.scale_length - .001) < 1e-7
mesh, = [o for o in scene.objects if o.type == 'MESH']
assert len(mesh.data.polygons) > 1000
guide, = [o for o in scene.objects if o.type == 'EMPTY']
assert guide.data.packed_file and guide.hide_render
assert tuple(guide.data.size) == (1, 1)
"""
        proc = subprocess.run([workshop._blender(), "--background", "--factory-startup",
                               "--disable-autoexec", "--python-exit-code", "1",
                               str(self.root / "scene.blend"), "--python-expr", check],
                              cwd=self.root, timeout=60, capture_output=True)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))

    def test_slab_is_only_a_guide_and_its_path_is_checked(self):
        # A thin shelf above the guide. No contact at rest, but the slab
        # crosses the shelf on the way out. The cassette is never cut.
        job = {}
        for key, data in (("body", box(14, 12, 10, 10.6)),
                          ("cassette", box(9, 5, 0, 2)),
                          ("slab", box(8, 4, 2.1, 9))):
            path = self.root / ("original-" + key + ".stl")
            path.write_bytes(data)
            job[key] = str(path)
        meta = self.run_job(**job)
        self.assertEqual([p["id"] for p in meta["parts"]], ["body", "cassette"])
        self.assertGreater(meta["parts"][0]["thinSamples"], 0)
        self.assertEqual(self.part("body")["dimensions"], [14, 12, .6])
        sweep = [c for c in meta["contacts"] if c["b"] == "slab"]
        self.assertFalse(sweep[0]["intersects"])
        self.assertTrue(any(c["intersects"] for c in sweep[1:]))
        self.assertFalse(sweep[-1]["intersects"])
        self.assertFalse((self.root / "slab.stl").exists())

    def test_cut_rejects_open_mesh_and_outside_planes(self):
        data = box(12, 14, 0, 10)
        path = self.root / "original.stl"
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "分割高度"):
            self.run_job(body=str(path), cutZ=10)
        path.write_bytes(data[:80] + struct.pack("<I", 11) + data[84:-50])
        with self.assertRaisesRegex(ValueError, "开口"):
            self.run_job(body=str(path), cutZ=4.5)
        self.assertFalse((self.root / "scene.blend").exists())

    def test_cassette_touch_is_distinct_from_penetration(self):
        body, cassette = self.root / "original.stl", self.root / "cassette.stl"
        body.write_bytes(box(14, 12, 0, 10))
        for bottom, expected in ((10, 0), (9.25, 24)):
            with self.subTest(bottom=bottom):
                original = box(8, 4, bottom, 18)
                cassette.write_bytes(original)
                report = self.run_job(body=str(body), cassette=str(cassette))
                contact, = report["contacts"]
                if contact["overlapMm3"] is None:
                    # Older Blender builds lack the Manifold solver.
                    self.assertIn("未能判定", report["warnings"][0])
                    continue
                self.assertEqual(contact["overlapMm3"], expected)
                if expected:
                    self.assertEqual(contact["boundsMm"], [[-4, -2, 9.25], [4, 2, 10]])
                    self.assertEqual(contact["regionsMm"], [contact["boundsMm"]])
                    self.assertIn("重叠约 24", report["warnings"][0])
                else:
                    self.assertIsNone(contact["boundsMm"])
                self.assertEqual(cassette.read_bytes(), original)

