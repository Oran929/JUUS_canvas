"""Check the actual 3MF transforms, not only the UI report."""
import hashlib
import itertools
import json
from pathlib import Path
import struct
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from features import print_handoff


def tetra(x=10, y=20, z=30, origin=(0, 0, 0)):
    ox, oy, oz = origin
    a, b, c, d = origin, (ox+x, oy, oz), (ox, oy+y, oz), (ox, oy, oz+z)
    return [(a, c, b), (a, b, d), (a, d, c), (b, c, d)]


def stl(faces):
    return struct.pack("<80sI", b"", len(faces)) + b"".join(
        struct.pack("<12x9f2x", *a, *b, *c) for a, b, c in faces)


def boxes(model):
    """Read the OPC model and apply 3MF row-vector instance transforms."""
    objects = {o.get("id"): o for o in model.findall("{*}resources/{*}object")}
    for item in model.findall("{*}build/{*}item"):
        obj = objects[item.get("objectid")]
        t = [float(n) for n in item.get("transform").split()]
        points = []
        for vertex in obj.findall("{*}mesh/{*}vertices/{*}vertex"):
            v = [float(vertex.get(k)) for k in "xyz"] + [1]
            points.append(tuple(sum(v[i]*t[i*3+j] for i in range(4)) for j in range(3)))
        for triangle in obj.findall("{*}mesh/{*}triangles/{*}triangle"):
            assert all(0 <= int(triangle.get(k)) < len(points) for k in ("v1", "v2", "v3"))
        yield [(min(axis), max(axis)) for axis in zip(*points)]


class PrintHandoffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out = self.root / "plates.3mf"

    def save(self, key, faces):
        path = self.root / (key + ".stl")
        path.write_bytes(stl(faces))
        return path

    def test_separate_parts_and_cassette_orientation(self):
        parts = dict(upper=self.save("upper", tetra(110, 60, 50, origin=(-10, 2, 78))),
                     lower=self.save("lower", tetra(135, 65, 76, origin=(0, -60, 2))),
                     cassette=self.save("cassette", tetra(86.2, 12, 116, origin=(-43, -5, 20))))
        report = print_handoff.build(parts, self.out)
        self.assertFalse(report["sliced"])
        self.assertTrue(report["plate"]["fits"])
        self.assertEqual(report["warnings"], [])
        self.assertEqual([p["key"] for p in report["parts"]], ["lower", "upper", "cassette"])
        for part in report["parts"]:
            self.assertEqual(part["sha256"], hashlib.sha256(parts[part["key"]].read_bytes()).hexdigest())
            self.assertTrue(part["closed"])
            self.assertEqual(part["triangles"], 4)
        self.assertEqual(report["parts"][0]["signedVolumeMm3"], 135*65*76/6)
        self.assertEqual(report["parts"][2]["plateDimensions"], [86.2, 116, 12])
        with ZipFile(self.out) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(json.loads(archive.read("Metadata/juu-handoff.json")), report)
            self.assertFalse(any("gcode" in name.lower() for name in archive.namelist()))
            root = ElementTree.fromstring(archive.read("3D/3dmodel.model"))
            self.assertEqual(root.get("unit"), "millimeter")
            bounds = list(boxes(root))
        self.assertEqual(len(bounds), 3)
        for part, box in zip(report["parts"], bounds):
            self.assertAlmostEqual(box[2][0], 0, places=5)
            self.assertTrue(all(7.99999 <= lo < hi <= 248.00001 for lo, hi in box[:2]))
            for (lo, hi), size in zip(box, part["plateDimensions"]):
                self.assertAlmostEqual(hi-lo, size, places=4)
        for one, other in itertools.combinations(bounds, 2):
            self.assertTrue(any(max(a-d, c-b) >= 7.99999 for (a,b), (c,d) in zip(one[:2], other[:2])))

    def test_consistent_negative_zero_and_reversed_winding(self):
        faces = tetra()
        faces[0] = ((-0.0, 0, 0), *faces[0][1:])
        body = self.save("body", faces)
        report = print_handoff.build({"body": body}, self.out)
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["parts"][0]["vertices"], 4)
        inside_out = self.save("body", [(a, c, b) for a, b, c in faces])
        report = print_handoff.build({"body": inside_out}, self.out)
        self.assertLess(report["parts"][0]["signedVolumeMm3"], 0)
        self.assertTrue(report["warnings"])

    def test_large_body_warns_without_scaling(self):
        part = self.save("body", tetra(x=300))
        report = print_handoff.build({"body": part}, self.out)
        self.assertFalse(report["plate"]["fits"])
        self.assertIn("分盘", report["warnings"][0])
        with ZipFile(self.out) as z:
            box = next(boxes(ElementTree.fromstring(z.read("3D/3dmodel.model"))))
            self.assertEqual(box[0][1]-box[0][0], 300)

    def test_topology_defects(self):
        good = tetra()
        cases = [
            ("boundaryEdges", good[:-1], 3),
            ("windingErrors", [good[0][::-1], *good[1:]], 3),
            ("nonManifoldEdges", good + [good[0], good[0][::-1]], 3),
            ("degenerateFaces", good + [((1, 0, 0), (2, 0, 0), (3, 0, 0))], 1),
            ("degenerateFaces", [((0, 0, 0),)*3], 1),
        ]
        for label, faces, count in cases:
            with self.subTest(label=label):
                report = print_handoff.build({"body": self.save("body", faces)}, self.out)
                self.assertEqual(report["parts"][0][label], count)
                self.assertFalse(report["parts"][0]["closed"])
                self.assertIsNone(report["parts"][0]["signedVolumeMm3"])
                self.assertTrue(report["warnings"])

    def test_scene_analysis_saved_with_export_without_masking_stl_defects(self):
        # Blender's polygon mesh may look closed before n-gon triangulation.
        good = tetra()
        upper = self.save("upper", good + [good[0], good[0][::-1]])
        lower = self.save("lower", good)
        analysis = dict(parts=[dict(id="upper", triangles=4, openEdges=0,
                                    nonManifoldEdges=0, samples=4, thinSamples=1)],
                        warnings=["疑似薄壁", "疑似薄壁"],
                        contacts=[dict(a="body", b="slab", intersects=True, dz=1.5)])
        report = print_handoff.build(dict(upper=upper, lower=lower), self.out, analysis=analysis)
        part = report["parts"][1]
        self.assertEqual(part["triangles"], 6)
        self.assertEqual(part["sceneTriangles"], 4)
        self.assertEqual(part["nonManifoldEdges"], 3)
        self.assertEqual(part["sceneNonManifoldEdges"], 0)
        self.assertFalse(part["closed"])
        self.assertEqual((part["samples"], part["thinSamples"]), (4, 1))
        self.assertEqual(report["contacts"], analysis["contacts"])
        self.assertEqual(len(report["warnings"]), 2)
        self.assertEqual(report["warnings"][0], "疑似薄壁")
        with ZipFile(self.out) as z:
            self.assertEqual(json.loads(z.read("Metadata/juu-handoff.json")), report)

    def test_disconnected_shells_warn_even_when_their_edges_are_closed(self):
        loose = tetra() + tetra(origin=(0, 0, 45))
        report = print_handoff.build({"body": self.save("body", loose)}, self.out)
        self.assertTrue(report["parts"][0]["closed"])
        self.assertEqual(report["parts"][0]["connectedComponents"], 2)
        self.assertIn("2 组独立网格", report["warnings"][0])

    def test_rejects_invalid_input_while_preserving_previous_export(self):
        self.out.write_bytes(b"previous export")
        body = self.save("body", tetra())
        for keys in [(), ("cassette",), ("body", "slab"), ("lower",), ("body", "upper", "lower")]:
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                print_handoff.build(dict.fromkeys(keys, body), self.out)
        with self.assertRaises(ValueError):
            print_handoff.build({"body": body}, body)
        for data in (b"solid", stl([]), stl(tetra())[:-1], stl(tetra())+b"\0", stl(tetra(x=float("nan"))),
                     stl(tetra(z=float("inf"))), struct.pack("<80sI", b"", 5000000)):
            body.write_bytes(data)
            with self.assertRaises(ValueError):
                print_handoff.build({"body": body}, self.out)
        self.assertEqual(self.out.read_bytes(), b"previous export")


if __name__ == "__main__":
    unittest.main()
