"""Scene placement and playback revisions on temporary files, without querying a controller."""

from pathlib import Path
import unittest
from unittest.mock import patch

import test_setup_safety as fixture


class Scene(unittest.TestCase):
    scene = fixture.SetupSafety.scene
    setUp = fixture.SetupSafety.setUp

    def test_loading_saved_defaults_restores_the_room(self):
        server = self.server
        server.save_setup(self.left, fixture.group(fixture.A, n=4))
        self.assertIsNone(server.save_builder(dict(keep="Default")))
        place = dict(x=3, y=0, z=0, rx=0, ry=0, rz=0, size=1, tall=1)
        self.assertIsNone(server.save_builder(dict(grid=0.5, snap=True, objects=dict(main=place))))
        self.assertTrue(server.builder()["unsaved"])
        self.assertIsNone(server.save_builder(dict(keep="Moved")))

        self.scene("later")
        self.assertIsNone(server.save_builder(dict(grid=0.5, snap=True, objects=dict(later=place))))
        self.assertIsNone(server.save_builder(dict(load="Default")))
        loaded = server.room_snapshot("main")["builder"]
        self.assertEqual(loaded["objects"], {"later": place})
        self.assertEqual(loaded["current"], "Default")
        self.assertFalse(loaded["unsaved"])
        self.assertIsNone(server.save_builder(dict(load="Moved")))
        self.assertEqual(server.builder()["objects"], {"main": place, "later": place})

        # Existing saves can have no stored placement for a light at its default position.
        data = server.builder_data()
        data["saved"]["Default"].pop("scenes")
        server.write_json(server.BUILDER, data)
        self.assertIsNone(server.save_builder(dict(load="Default")))
        self.assertEqual(server.builder()["objects"], {})

    def test_thin_maps_keep_their_height_and_last_move(self):
        for height in (0.02, 0.05, 0.0759, 6):
            body = fixture.group(fixture.A, n=4)
            body["layout"]["tall"] = height
            self.server.save_setup(self.left, body)
            self.assertEqual(self.e.layout_snapshot()["tall"], height)
            place = dict(x=3, y=0, z=0, rx=0, ry=0, rz=0, size=1, tall=height)
            bend = [[0, 0, 0], [1, 0, 0]]
            self.assertIsNone(self.server.save_builder(dict(grid=0.5, snap=True, objects=dict(main=place),
                                                            bends=dict(main=bend), out=dict(main=True))))
            self.assertIn("main", self.server.builder()["out"])
            self.assertIsNone(self.server.save_builder(dict(grid=0.5, snap=True, objects={}, out=dict(main=False))))
            reloaded = self.server.builder()
            self.assertEqual(reloaded["objects"]["main"], place)
            self.assertEqual(reloaded["bends"]["main"], bend)
            self.assertNotIn("main", reloaded["out"])
        for invalid in (True, 0.019, 6.001):
            self.assertIsNone(self.server.tidy_place(dict(place, tall=invalid)))

    def test_active_design_revision_tracks_script_and_phone_settings(self):
        e = self.e
        self.server.save_setup(self.left, fixture.group(fixture.A, n=4))
        uid = e.design_id("Test")
        self.assertIsNone(e.playing_revision(uid))
        script = Path(e.LIBRARY, uid + ".js")
        settings = Path(e.LIBRARY, uid + ".settings")
        self.assertIsNone(e.save_design(uid, dict(fps=[12], frames=[1]), bytes(12), e.map_mark(),
                                        [(str(script), b"// example"), (str(settings), b"[]")]))
        lead = dict(mode=dict(mode="rt"), movies=[])
        with patch.object(e, "on_all", return_value=({e.CONTROLLERS[0]: lead}, [])), patch.object(e.STREAMER, "current", uid):
            def revision():
                return e.get_state()["playingRevision"]
            original = revision()
            self.assertTrue(original)
            self.assertEqual(original, revision())
            settings.write_text('[{"value":"red"}]')
            recolored = revision()
            self.assertNotEqual(original, recolored)
            script.write_text("// new effect")
            self.assertNotEqual(recolored, revision())
            lead["mode"]["mode"] = "off"
            self.assertIsNone(revision())
