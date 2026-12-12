"""Interactive 3D models are not image nodes or opaque review attachments."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import struct
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import quote

import server
from features import model_nodes

if __package__:
    from .test_prompt_nodes import png
else:
    from test_prompt_nodes import png


TRIANGLE = (0, 0, 0, 1, 0, 0, 0, 1, 0)
BINARY = struct.pack("<80sI12fH", b"solid fake-ascii", 1, 0, 0, 1, *TRIANGLE, 0)
ASCII = b"""solid plate
facet normal 0 0 1
outer loop
vertex 0 0 0
vertex 1e-2 0 0
vertex -.5 0 1
endloop
endfacet
endsolid plate
"""


def glb(edit=None, texture=None):
    data = struct.pack("<9f3H", *TRIANGLE, 0, 1, 2)
    doc = dict(asset={"version": "2.0"}, scenes=[{"nodes": [0]}], nodes=[{"mesh": 0}],
               meshes=[{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
               bufferViews=[{"buffer": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
               accessors=[{"bufferView": 0, "type": "VEC3", "count": 3, "componentType": 5126,
                           "min": [0, 0, 0], "max": [1, 1, 0]},
                          {"bufferView": 1, "type": "SCALAR", "count": 3, "componentType": 5123}])
    if texture:
        data += b"\0\0"
        doc["images"] = [{"bufferView": 2, "mimeType": "image/png"}]
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": len(texture)})
        data += texture
    doc["buffers"] = [{"byteLength": len(data)}]
    if edit:
        edit(doc)
    encoded = json.dumps(doc).encode()
    encoded += b" " * (-len(encoded) % 4)
    data += b"\0" * (-len(data) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(encoded) + len(data), len(encoded), b"JSON")
            + encoded + struct.pack("<I4s", len(data), b"BIN\0") + data)


class ModelFormatTests(unittest.TestCase):
    def test_stl_binary_and_multi_solid_text(self):
        for example in (BINARY, ASCII, b"\xef\xbb\xbf" + ASCII * 2):
            self.assertEqual(model_nodes.validate("底座.STL", example), "stl")
        for bad in (BINARY[:-1], BINARY[:84], BINARY + b"extra", b"solid\nendsolid",
                    BINARY[:84] + struct.pack("<f", float("nan")) + BINARY[88:],
                    ASCII.replace(b"1e-2", b"inf"), ASCII.replace(b"vertex", b"skip", 1)):
            with self.subTest(start=bad[:40]), self.assertRaises(ValueError):
                model_nodes.validate("a.stl", bad)
        with patch.object(model_nodes, "MAX_TRIANGLES", 1), self.assertRaises(ValueError):
            model_nodes.validate("a.stl", ASCII * 2)
        with patch.object(model_nodes, "MAX_TRIANGLES", 1):
            self.assertEqual(model_nodes.validate("plate.stl", BINARY), "stl")
            with self.assertRaises(ValueError):
                model_nodes.validate("plate.stl", BINARY[:80] + struct.pack("<I", 2) + BINARY[84:] * 2)

    def test_glb_rejects_external_resources_and_bad_or_unbounded_geometry(self):
        self.assertEqual(model_nodes.validate("模型.glb", glb(texture=png(1))), "glb")
        changes = [
            lambda d: d["buffers"][0].update(uri="../sibling.bin"),
            lambda d: d.update(images=[{"uri": "https://example.invalid/texture.png"}]),
            lambda d: d.update(extras={"URI": "file:///private/image.png"}),
            lambda d: d.update(extensionsUsed=["KHR_draco_mesh_compression"]),
            lambda d: d["bufferViews"][0].update(extensions={"EXT_meshopt_compression": {}}),
            lambda d: d["accessors"][0].update(count=2**31),
            lambda d: d["accessors"][0].update(sparse={}),
            lambda d: d["accessors"][0].update(bufferView=False),
            lambda d: d["bufferViews"][0].update(byteOffset=42),
            lambda d: d["meshes"][0]["primitives"][0].update(mode=0),
            lambda d: d.update(nodes=[{"children": [0]}]),
            lambda d: d.update(nodes=[{"mesh": 0}, {"children": [1]}]),
            lambda d: d.update(nodes=[{"mesh": 0}], scenes=[{"nodes": [0, 0]}]),
        ]
        for edit in changes:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                model_nodes.validate("a.glb", glb(edit))
        for data in (glb()[:-1], glb() + b"x", glb()[:-4] + b"\xff\xff\0\0",
                     glb(texture=png(1)[:16] + struct.pack(">I", 8193) + png(1)[20:])):
            with self.assertRaises(ValueError):
                model_nodes.validate("a.glb", data)
        with patch.object(model_nodes, "MAX_TRIANGLES", 1), self.assertRaises(ValueError):
            model_nodes.validate("a.glb", glb(lambda d: d.update(nodes=[{"mesh": 0}] * 2)))

    def test_repeated_glb_views_and_attributes_cannot_expand_without_bound(self):
        # Reuse the tiny fixture's bytes in otherwise legal views/accessors.
        # A model with few source bytes can still cost too much to unpack.
        for key in ("bufferViews", "accessors"):
            data = glb(lambda doc: doc[key].extend([doc[key][0]] * 3))
            with self.subTest(key=key), patch.object(model_nodes, "MAX_SIZE", 64), self.assertRaises(ValueError):
                model_nodes.validate_glb(data)


class ModelNodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        providers = patch.object(server, "provider_status", return_value={})
        providers.start()
        self.addCleanup(providers.stop)
        self.workspace = server.Workspace(Path(temporary.name), None)
        self.addCleanup(self.workspace.lock_file.close)
        self.canvas = self.workspace.active()
        listener = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        listener.workspace = self.workspace
        self.addCleanup(listener.server_close)
        self.address = listener.server_address
        thread = Thread(target=listener.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(listener.shutdown)

    def request(self, path, data=None, name=None, expected=200):
        conn = HTTPConnection(*self.address, timeout=5)
        try:
            headers = {}
            if name:
                headers["X-Model-Name"] = quote(name, safe="")
            if isinstance(data, dict):
                data = json.dumps(data).encode()
                headers["Content-Type"] = "application/json"
            conn.request("GET" if data is None else "POST", path, data, headers)
            response = conn.getresponse()
            result = response.read()
            self.assertEqual(response.status, expected, result[:200])
            return json.loads(result) if response.headers.get_content_type() == "application/json" else result
        finally:
            conn.close()

    def upload(self, name="手板.stl", data=BINARY, query="projectId=default", expected=201):
        return self.request("/api/models/upload?" + query, data, name, expected)

    def test_project_scoping_image_independence_and_original_preservation(self):
        self.assertEqual(self.request("/api/state")["models"], [])
        source = self.canvas.add_upload(png(1), "image/png")["id"]
        first = self.upload(query=f"projectId=default&sourceNodeId={source}&x=-24.5&y=100")
        self.assertEqual(first["sourceNodeId"], source)
        self.assertEqual(first["boardPosition"], {"x": -24.5, "y": 100})
        self.assertEqual(first["fileId"], hashlib.sha256(BINARY).hexdigest())
        self.assertEqual(first["url"], "/api/handoff/models/default/" + first["fileId"])
        self.assertEqual(self.request(first["url"]), BINARY)
        second = self.upload("另一张卡.STL")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["fileId"], second["fileId"])
        self.assertEqual(second["name"], "另一张卡.STL")
        self.assertEqual(self.request("/api/state")["projects"][0]["modelCount"], 2)
        for action in ("final", "nodes/delete"):
            self.request("/api/" + action, {"projectId": "default", "nodeId": first["id"]}, expected=404)
        with self.assertRaises(server.RequestError):
            self.canvas.selection({"baseId": first["id"]})
        self.assertEqual(len(self.canvas.snapshot()["nodes"]), 1)
        other = self.workspace.create_project({"name": "另一个工程"})["projectId"]
        self.request(first["url"].replace("default", other), expected=404)
        self.request("/api/models/delete", {"projectId": other, "modelId": first["id"]}, expected=404)
        form = {"projectId": "default", "modelId": second["id"]}
        pos = {"x": 41.5, "y": -220}
        self.request("/api/models/position", dict(form, position=pos))
        self.request("/api/models/source", dict(form, sourceNodeId=source))
        self.request("/api/nodes/delete", {"projectId": "default", "nodeId": source})
        self.assertIsNone(self.canvas.snapshot()["models"][0]["sourceNodeId"])
        self.request("/api/models/delete", dict(form, modelId=first["id"]))
        saved = server.Canvas(self.canvas.directory, use_lock=False).snapshot()
        self.assertEqual(saved["models"], [dict(second, boardPosition=pos)])
        self.assertEqual(self.request("/api/state")["models"], [])
        self.request("/api/models/delete", form)
        self.assertEqual(self.request(first["url"]), BINARY)

    def test_pins_are_per_node_validated_and_retry_safe(self):
        model = self.upload("model.glb", glb())
        form = {"projectId": "default", "modelId": model["id"]}
        pin = {"id": "pin1", "point": {"x": 1.25, "y": -2, "z": 0}, "text": "底座加厚",
               "direction": {"x": .6, "y": -.8, "z": 0}}
        url = "/api/models/pin"
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: self.request(url, dict(form, pin=pin)), range(3)))
        self.assertEqual([p["text"] for p in results[0]["pins"]], ["底座加厚"])
        self.assertEqual(results[0]["pins"][0]["direction"], pin["direction"])
        self.assertEqual(server.Canvas(self.canvas.directory, use_lock=False).snapshot()["models"], [results[0]])
        self.request(url, dict(form, pin=dict(pin, text="另一处")), expected=409)
        for bad in (dict(pin, text=" "), dict(pin, text="a" * 501), dict(pin, id="../pin"),
                    dict(pin, direction={"x": 0, "y": 0, "z": 0}),
                    dict(pin, point={"x": 1, "y": 1}), dict(pin, point={"x": 1, "y": True, "z": 2}),
                    dict(pin, point={"x": float("inf"), "y": 1, "z": 2})):
            self.request(url, dict(form, pin=bad), expected=400)
        self.request(url, dict(form, pin=pin, deletePinId="pin1"), expected=400)
        with patch.object(model_nodes, "MAX_PINS", 1):
            self.request(url, dict(form, pin=dict(pin, id="pin2")), expected=400)
        self.assertEqual(self.request(url, dict(form, deletePinId="pin1")), model)

    def test_reject_before_storage_and_leave_existing_handoff_upload_unchanged(self):
        for name in ("../x.stl", "sub\\x.stl", "x.blend", "x.glb", "x.obj"):
            self.upload(name, expected=422)
        self.upload(query="projectId=default&x=nan&y=0", expected=400)
        self.upload(query="projectId=default&sourceNodeId=missing", expected=404)
        self.upload(query="", expected=400)
        with patch.object(model_nodes, "MAX_SIZE", 4):
            self.upload(expected=413)
        self.assertFalse((self.canvas.directory / "handoff-models").exists())
        self.request("/api/handoff/models?projectId=default", b"opaque", "review.blend", 201)
        self.assertEqual(self.request("/api/state")["models"], [])
