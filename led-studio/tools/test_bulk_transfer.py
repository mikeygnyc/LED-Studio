"""Exercise Studio's bulk endpoints against isolated source and destination data folders."""
import http.client
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

STUDIO = Path(__file__).resolve().parents[1]


class BulkTransfer(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def installation(self, name, scenes):
        root = self.root / name
        root.mkdir()
        args = ["server.py", "--data", str(root), "--config", str(root / "config.json"),
                "--layout", str(root / "layout.json")]
        spec = importlib.util.spec_from_file_location("bulk_test_" + name, STUDIO / "server.py")
        front = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(STUDIO), *sys.path]), patch.object(sys, "argv", args):
            spec.loader.exec_module(front)
            for sid, title in scenes:
                scene = {"id": sid, "name": title}
                front.load_engine(scene, start=False)
                self.addCleanup(scene["engine"].POOL.shutdown)
                front.SCENES.append(scene)
        front.HERE = str(root)
        effects = root / "studio" / "my-effects"
        effects.mkdir(parents=True)
        for scene in front.SCENES:
            scene["engine"].MY_EFFECTS = str(effects)
            scene["engine"].DELETED = str(effects / ".deleted")
        front.KEPT["ready"] = True
        front.save_scenes()
        return front, root, effects

    def serve(self, front):
        server = front.Listener(("127.0.0.1", 0), front.Front)
        port = server.server_address[1]
        front.PORTS.update(remote=port, studio=port)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        return port

    def request(self, port, method="GET", query="", data=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request(method, "/studio/api/bulk-transfer" + query, body=data)
            response = connection.getresponse()
            body = response.read()
            return response.status, body if response.getheader("Content-Type") == "application/zip" else json.loads(body)
        finally:
            connection.close()

    def test_export_can_be_polled_while_zip_creation_is_blocked(self):
        front, _, _ = self.installation("source", [("main", "Porch")])
        port = self.serve(front)
        status, inventory = self.request(port, query="?inventory=1")
        self.assertEqual(status, 200)
        selection = json.dumps({"objects": [row["key"] for row in inventory["objects"]]})
        release = threading.Event()
        original = front.bulk_snapshot

        def slow_snapshot(*args):
            if not release.wait(10):
                raise RuntimeError("Export was not released by the test.")
            return original(*args)

        with patch.object(front, "bulk_snapshot", side_effect=slow_snapshot):
            try:
                status, job = self.request(port, "POST", "?export=1", selection)
                self.assertEqual(status, 202)
                query = "?export=" + job["token"]
                self.assertEqual(self.request(port, query=query), (200, {"ready": False}))
            finally:
                release.set()

        deadline = time.monotonic() + 5
        while True:
            status, job = self.request(port, query=query)
            self.assertEqual(status, 200, job)
            if job["ready"]:
                break
            self.assertLess(time.monotonic(), deadline, "Export never became ready.")
            time.sleep(0.01)

        status, data = self.request(port, query=query + "&download=1")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertIsNone(archive.testzip())
        self.assertEqual(self.request(port, query=query)[0], 404)

    def test_default_round_trip_and_preserve_destination_access(self):
        source, root, effects = self.installation("source", [("main", "Porch"), ("garden", "Garden")])
        target, dest, target_effects = self.installation("target", [("main", "My lights"), ("other", "Keep me")])
        source.SYNC.update(main=2, garden=2)
        source.save_scenes()
        source.keep_settings(hosts=["studio.example"], sessions={"private-session": 9999999999})
        target.keep_settings(sessions={"target-session": 9999999999})
        (effects / "Snow.js").write_text("// Snow")
        (target_effects / ".deleted").write_text("Snow\nOther\n")
        (target_effects / "Local.js").write_text("// keep")
        scene = source.SCENES[1]["engine"]
        scene.remember(level=72, schedule=[{"time": "18:00", "action": "off"}])
        source.write_json(scene.CONFIG_PATH, {"controllers": [{"name": "Garden lights", "ip": "192.168.1.8", "leds": 1,
                                                              "bytes": 3, "excluded": [[0, 1]]}]})
        layout = {"ledCount": 1, "coords": [0, 0, 0], "strings": [[0, 1]],
                  "devices": [{"name": "Garden lights", "offset": 0, "leds": 1}]}
        source.write_json(scene.LAYOUT, layout)
        saved_map = Path(source.bulk_map_path(scene.LAYOUT, "studio"))
        saved_map.parent.mkdir()
        source.write_json(str(saved_map), layout)
        source.write_json(source.BUILDER, {"saved": {"Winter": {"scenes": ["main", "garden"], "objects": {}}}})
        uid = scene.design_id("Snow")
        source.write_json(str(Path(scene.LIBRARY) / (uid + ".json")), {"name": "Snow", "id": uid, "frames": 1, "fps": 12})
        (Path(scene.LIBRARY) / (uid + ".bin")).write_bytes(b"RGB")
        (Path(scene.LIBRARY) / (uid + ".settings")).write_text("[]")
        source.KEPT["lists"] = [{"id": "winter01", "name": "Winter playlist", "seconds": 123, "category": None,
                                 "effects": ["Snow"], "ids": [uid]}]
        source.write_json(source.CATEGORIES, {"categories": ["Winter"], "effects": {"Snow": ["Winter"]}})

        source_port = self.serve(source)
        status, inventory = self.request(source_port, query="?inventory=1")
        self.assertEqual(status, 200, inventory)
        selection = json.dumps({"objects": [row["key"] for row in inventory["objects"]]})
        status, exported = self.request(source_port, "POST", "?download=1", selection)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(exported)) as archive:
            content = archive.read("manifest.json")
            self.assertNotIn(b"private-session", content)
            rows = json.loads(content)["objects"]
            self.assertEqual({row["type"] for row in rows}, set(source.bulk_transfer.TYPES))
        port = self.serve(target)
        status, queued = self.request(port, "POST", data=exported)
        self.assertEqual(status, 202, queued)
        self.assertEqual(queued["objects"], len(rows))
        self.assertFalse((target_effects / "Snow.js").exists())
        self.assertTrue(target.bulk_apply_pending())
        self.assertEqual(self.request(port)[1]["state"], "applied")
        self.assertEqual((target_effects / ".deleted").read_text(), "Other\n")
        self.assertEqual((target_effects / "Snow.js").read_text(), "// Snow")
        self.assertTrue((target_effects / "Local.js").exists())
        self.assertEqual(target.settings()["sessions"], {"target-session": 9999999999})
        self.assertEqual(target.settings()["hosts"], ["studio.example"])
        config, layout_path, data = target.scene_files("garden")
        self.assertEqual(target.read_dict(config)["controllers"][0]["excluded"], [[0, 1]])
        self.assertEqual(target.read_dict(layout_path), layout)
        self.assertEqual(target.read_dict(target.bulk_map_path(layout_path, "studio")), layout)
        self.assertEqual(target.read_dict(Path(data) / "remote-state.json")["level"], 72)
        self.assertEqual((Path(data) / "library" / (uid + ".bin")).read_bytes(), b"RGB")
        self.assertEqual(target.read_dict(target.PLAYLISTS)["playlists"][0]["ids"], [uid])
        self.assertIn("Winter", target.read_dict(target.BUILDER)["saved"])
        self.assertIn("Winter", target.read_dict(target.CATEGORIES)["effects"]["Snow"])
        registry = target.read_dict(target.REGISTRY)
        self.assertEqual(registry["sync"], {"main": 2, "garden": 2})
        self.assertEqual([row["id"] for row in registry["scenes"]], ["main", "garden", "other"])

    def test_type_and_name_filters_on_both_operations(self):
        source, _, effects = self.installation("source", [("main", "Porch")])
        target, _, target_effects = self.installation("target", [("main", "Keep name")])
        for name in ("Snow", "Snow Glow", "Rain"):
            (effects / (name + ".js")).write_text("// " + name)
        status, exported = self.request(self.serve(source), query="?download=1&type=effect&type=scene&name=sNoW")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(exported)) as archive:
            rows = json.loads(archive.read("manifest.json"))["objects"]
            self.assertCountEqual([row["name"] for row in rows], ["Snow", "Snow Glow"])
        port = self.serve(target)
        status, info = self.request(port, "POST", "?type=effect&name=gLoW", exported)
        self.assertEqual(status, 202, info)
        self.assertEqual(info["objects"], 1)
        self.assertEqual(self.request(port, "POST", data=exported)[0], 409)
        self.assertEqual(self.request(port, "DELETE")[0], 200)
        self.assertFalse(target.bulk_apply_pending())
        self.assertEqual(self.request(port, "POST", "?type=effect&name=gLoW", exported)[0], 202)
        self.assertTrue(target.bulk_apply_pending())
        self.assertEqual([p.name for p in target_effects.glob("*.js")], ["Snow Glow.js"])
        self.assertEqual(target.read_dict(target.REGISTRY)["scenes"][0]["name"], "Keep name")
        self.assertEqual(self.request(port, "POST", "?type=map", exported)[0], 400)

    def test_reject_unexpected_zip_paths_without_queuing(self):
        front, _, _ = self.installation("target", [("main", "Porch")])
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format": "led-studio-bulk", "version": 1, "objects": []}))
            archive.writestr("../config.json", "{}")
        port = self.serve(front)
        self.assertEqual(self.request(port, "POST", data=data.getvalue())[0], 400)
        self.assertEqual(self.request(port)[1], {})

    def test_inventory_exports_only_the_chosen_object_identities(self):
        source, _, effects = self.installation("source", [("main", "Porch"), ("garden", "Garden")])
        name = "Snow"
        (effects / (name + ".js")).write_text("// Snow")
        for scene in source.SCENES:
            engine = scene["engine"]
            uid = engine.design_id(name)
            base = Path(engine.LIBRARY) / uid
            base.with_suffix(".json").write_text(json.dumps({"id": uid, "name": name, "frames": 1, "fps": 12}))
            base.with_suffix(".bin").write_bytes(b"RGB")
        port = self.serve(source)
        status, inventory = self.request(port, query="?inventory=1")
        self.assertEqual(status, 200, inventory)
        snow = [row for row in inventory["objects"] if row["name"] == name]
        self.assertCountEqual([row["detail"] for row in snow], ["My effects script", "Porch", "Garden"])
        key = next(row["key"] for row in snow if row.get("scene") == "garden")
        status, data = self.request(port, "POST", "?download=1", json.dumps({"objects": [key]}))
        self.assertEqual(status, 200, data)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            rows = json.loads(archive.read("manifest.json"))["objects"]
            self.assertEqual([(row["scene"], row["name"]) for row in rows], [("garden", name)])
        self.assertEqual(self.request(port, "POST", "?download=1", '{"objects":[]}')[0], 400)

    def test_inspect_then_overwrite_merge_and_skip_in_one_import(self):
        source, _, effects = self.installation("source", [("main", "Imported")])
        target, _, target_effects = self.installation("target", [("main", "Kept")])
        (effects / "Snow.js").write_text("// imported")
        (effects / "Rain.js").write_text("// unselected")
        (target_effects / "Snow.js").write_text("// old")
        (target_effects / "Local.js").write_text("// local")
        source.write_json(source.BUILDER, {"saved": {"Common": {"objects": {}}, "New": {"objects": {}}}})
        target.write_json(target.BUILDER, {"saved": {"Common": {"old": True}, "Local": {}}})
        status, data = self.request(self.serve(source), query="?download=1&type=effect&type=scene&type=arrangement")
        self.assertEqual(status, 200, data)
        port = self.serve(target)
        status, info = self.request(port, "POST", "?inspect=1", data)
        self.assertEqual(status, 200, info)
        self.assertCountEqual([row["name"] for row in info["objects"]], ["Common", "New", "Snow", "Rain", "Imported"])
        indexes = [row["index"] for row in info["objects"] if row["name"] != "Rain"]
        self.assertEqual(self.request(port)[1], {})
        status, queued = self.request(port, "POST", "?apply=1", json.dumps({
            "token": info["token"], "actions": {"effect": "overwrite", "scene": "skip", "arrangement": "merge"},
            "objects": indexes,
        }))
        self.assertEqual(status, 202, queued)
        self.assertEqual(queued["objects"], 3)
        self.assertTrue((target_effects / "Local.js").exists())
        self.assertEqual(self.request(port, "POST", "?restart=1")[0], 202)
        self.assertTrue(target.BULK_RESTART.is_set())
        self.assertEqual(self.request(port, "DELETE")[0], 409)
        self.assertTrue(target.bulk_apply_pending())
        self.assertEqual((target_effects / "Snow.js").read_text(), "// imported")
        self.assertFalse((target_effects / "Local.js").exists())
        self.assertFalse((target_effects / "Rain.js").exists())
        self.assertEqual(target.read_dict(target.BUILDER)["saved"], {
            "Common": {"objects": {}}, "New": {"objects": {}}, "Local": {},
        })
        self.assertEqual(target.read_dict(target.REGISTRY)["scenes"], [{"id": "main", "name": "Kept"}])

    def test_install_rolls_back_when_a_later_file_cannot_be_replaced(self):
        front, root, _ = self.installation("target", [("main", "Porch")])
        first, second = root / "first.json", root / "second.json"
        first.write_bytes(b"original")
        replace = os.replace

        def fail_second(source, destination):
            if destination == second:
                raise OSError("replace failed")
            replace(source, destination)

        with patch.object(os, "replace", side_effect=fail_second):
            with self.assertRaises(OSError):
                front.bulk_transfer.install(None, {first: b"updated", second: b"new"})
        self.assertEqual(first.read_bytes(), b"original")
        self.assertFalse(second.exists())
