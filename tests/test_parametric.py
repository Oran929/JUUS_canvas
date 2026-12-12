"""Geometry regression tests without a system OpenSCAD dependency."""
from collections import Counter
import math
from pathlib import Path
import struct
import subprocess
import unittest
from unittest.mock import patch

from features import model_nodes, parametric


def faces(data):
    return struct.iter_unpack("<12f2x", memoryview(data)[84:])


def bounds(data):
    vertices = [row[i:i+3] for row in faces(data) for i in (3, 6, 9)]
    return [(min(values), max(values)) for values in zip(*vertices)]


class GeometryTests(unittest.TestCase):
    def assert_closed(self, data):
        model_nodes.validate_stl(data)
        edges, volume = Counter(), 0
        for row in faces(data):
            a, b, c = row[3:6], row[6:9], row[9:]
            edges.update(((a, b), (b, c), (c, a)))
            cross = [(b[i-2] - a[i-2]) * (c[i-1] - a[i-1]) -
                     (b[i-1] - a[i-1]) * (c[i-2] - a[i-2]) for i in range(3)]
            self.assertGreater(sum(x*y for x, y in zip(row, cross)), 0)
            self.assertAlmostEqual(math.hypot(*row[:3]), 1, places=5)
            volume += sum(x*y for x, y in zip(a, cross)) / 6
        self.assertTrue(all(n == edges[b, a] == 1 for (a, b), n in edges.items()))
        self.assertGreater(volume, 0)
        return volume

    def test_catalog_and_numeric_limits(self):
        entries = parametric.catalog()["templates"]
        self.assertEqual([entry["kind"] for entry in entries], ["stand", "cassette", "assembly"])
        for entry in entries:
            self.assertEqual({f["key"]: f["default"] for f in entry["fields"]},
                             parametric.normalize(entry["kind"], {}))
        for kind, values in (("unknown", {}), ([], {}), ("stand", []), ("stand", {"nonsense": 0}),
                             ("stand", {"width": True}), ("stand", {"height": "12; echo();"}),
                             ("stand", {"gap": 0.65}), ("stand", {"width": float("nan")}),
                             ("stand", {"width": float("inf")}), ("stand", {"width": 141}),
                             ("stand", {"slot_depth": 18}), ("stand", {"height": 15, "radius": 14}),
                             ("stand", {"tilt": 20, "height": 35, "slot_depth": 30, "depth": 30}),
                             ("cassette", {"slab_height": 100, "exposed_at_top": 55}),
                             ("assembly", {"show_slab": 0.5})):
            with self.subTest(kind=kind, values=values), self.assertRaises(ValueError):
                parametric.normalize(kind, values)

    def test_reference_stand_extremes_and_unrounded_section(self):
        # Volumes of the original studio demo and its three boundary samples.
        cases = [({}, 69296.884927),
                 (dict(width=70, depth=30, gap=5, tilt=20), 32141.704398),
                 (dict(width=140, depth=60, gap=0.6, tilt=0), 147814.502276),
                 (dict(width=70, depth=30, gap=0.6, tilt=20), 36074.905418)]
        for params, volume in cases:
            with self.subTest(params=params):
                data, parts = parametric.generate("stand", params)
                self.assertEqual(parts, [{"id": "stand", "count": 164}])
                self.assertAlmostEqual(self.assert_closed(data), volume, places=3)
        data, _ = parametric.generate("stand", dict(radius=0, bevel=0, tilt=0, gap=1))
        self.assertEqual(bounds(data), [(-48, 48), (-21, 21), (0, 18)])
        self.assertAlmostEqual(self.assert_closed(data), (42*18-12)*96)
        for params in (dict(radius=0), dict(bevel=0)):
            self.assert_closed(parametric.generate("stand", params)[0])

    def test_stand_preserves_width_normal_to_inclined_slot(self):
        data, _ = parametric.generate("stand", dict(gap=2.4, tilt=18))
        bottom = {v[1] for row in faces(data) for v in (row[3:6], row[6:9], row[9:])
                  if v[2] == 6 and abs(v[1]) < 10}
        self.assertEqual(len(bottom), 2)
        self.assertAlmostEqual((max(bottom) - min(bottom)) * math.cos(math.radians(18)), 2.4, places=5)

    def test_source_exports_and_missing_openscad(self):
        self.assertIn("gap = 1.8;", parametric.scad("stand", {"gap": 1.8}))
        self.assertIn("slab_thickness = 8;", parametric.scad("cassette", {"slab_thickness": 8}))
        with self.assertRaises(ValueError):
            parametric.scad("assembly", {})
        with patch.object(parametric, "_openscad", return_value=None):
            self.assertFalse(parametric.catalog()["openscad"])
            with self.assertRaisesRegex(ValueError, "安装 OpenSCAD"):
                parametric.generate("cassette", {})
            self.assert_closed(parametric.generate("stand", {})[0])

    @patch.object(parametric, "_openscad", return_value="/app/OpenSCAD")
    def test_only_fixed_scad_is_built_and_reused_across_assemblies(self, _):
        model = parametric.generate("stand", {})[0]
        parametric._compile_cassette.cache_clear()
        self.addCleanup(parametric._compile_cassette.cache_clear)

        def run(cmd, cwd, timeout, **options):
            self.assertIn("binstl", cmd)
            self.assertIn("CGAL", cmd)
            self.assertLessEqual(timeout, 30)
            self.assertFalse(options.get("shell"))
            root = Path(cwd)
            self.assertEqual((root / cmd[-1]).read_text(), parametric.scad("cassette", {}))
            (root / "cassette.stl").write_bytes(model)
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(subprocess, "run", side_effect=run) as process:
            with self.assertRaises(ValueError):
                parametric.generate("cassette", {"script": "external.scad"})
            self.assertEqual(parametric.generate("cassette", {})[0], model)
            merged, parts = parametric.generate("assembly", {}, body=model)
            self.assertEqual([p["id"] for p in parts], ["body", "cassette", "slab"])
            self.assertEqual(len(merged), 84 + sum(p["count"] for p in parts) * 50)
            self.assertEqual(merged[84:len(model)], model[84:])
            slab = struct.pack("<80sI", b"", parts[-1]["count"]) + merged[84+2*(len(model)-84):]
            self.assert_closed(slab)
            self.assertEqual(bounds(slab), [(-40.5, 40.5), (-3.5, 3.5), (29, 169)])
            moved, parts = parametric.generate("assembly", dict(body_x=-2, body_y=4, body_z=5, show_slab=0), model)
            self.assertEqual([p["id"] for p in parts], ["body", "cassette"])
            self.assertEqual(bounds(moved[:len(model)]), [(-50, 46), (-17, 25), (5, 23)])
            self.assertEqual(moved[len(model):], model[84:])
            process.assert_called_once()

    def test_thicker_slab_tracks_fixed_rear_mount(self):
        body = parametric.generate("stand", {})[0]
        with patch.object(parametric, "_cassette", return_value=body):
            data, parts = parametric.generate("assembly", {"slab_thickness": 8}, body)
        count = parts[-1]["count"]
        slab = struct.pack("<80sI", b"", count) + data[-50*count:]
        self.assertEqual(bounds(slab)[1], (-4.5, 3.5))
        self.assert_closed(slab)

    def test_reject_invalid_assembly_bodies_and_too_many_faces(self):
        data = parametric.generate("stand", {})[0]
        broken = bytearray(data)
        struct.pack_into("<f", broken, 96, float("nan"))
        with patch.object(parametric, "_cassette", return_value=data):
            for body in (None, b"solid", data[:-1], bytes(broken)):
                with self.assertRaises(ValueError):
                    parametric.generate("assembly", {}, body)
            with self.assertRaises(ValueError):
                parametric.generate("assembly", {"body_y": 1}, bytes(broken))
            with patch.object(model_nodes, "MAX_TRIANGLES", 300), self.assertRaisesRegex(ValueError, "装配"):
                parametric.generate("assembly", {"show_slab": 0}, data)

    def test_openscad_timeout_and_topology(self):
        with patch.object(parametric, "_openscad", return_value="/invalid/OpenSCAD"), \
                patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("OpenSCAD", 20)):
            with self.assertRaisesRegex(ValueError, "超时"):
                parametric.generate("cassette", {})
        sample = parametric.generate("stand", {})[0]
        for data in (sample[:80] + struct.pack("<I", 163) + sample[134:],
                     sample[:84] + bytes(50) + sample[134:]):
            with self.assertRaisesRegex(ValueError, "闭合"):
                parametric._check_cassette(data)


if __name__ == "__main__":
    unittest.main()
