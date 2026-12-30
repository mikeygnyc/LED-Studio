#!/usr/bin/env python3
"""Serve LED Studio and the Remote from one Python 3 process.

The server uses ttls for Twinkly HTTP control. Connect it to the same network as the lights.
Open http://<address>:<port>/ for the Remote. Use it on a phone to start a design.
Open http://<address>:<port>/studio/ for the 3D view and effect editor.

A scene is a named group of lights. Each scene has its own designs, playlist, timers, and settings.
The server loads a copy of engine.py for each scene. It sends requests to the selected scene.
The led_scene cookie identifies the Remote scene. led_studio_scene identifies the Studio scene.
The server controls optional PIN access. engine.py controls communication with the lights.

The first scene uses the supplied configuration, data folder, and layout paths.
Later scenes use <data>/scenes/<id>/.
Each option below has a matching environment variable.
- --config <file> or LED_STUDIO_CONFIG selects the controller file for the first scene.
  The default is config.json next to this file.
- --data <folder> or LED_STUDIO_DATA selects the data folder.
  The folder contains the library, previews, settings, and scene list.
  The default is the folder that contains this file.
- --layout <file> or LED_STUDIO_LAYOUT selects the map file for the first scene.
  The default is layout.json next to this file.
- --secure-port <n> or LED_STUDIO_SECURE_PORT selects the HTTPS port for camera access.
  The default is 8443 or the next available port. Use 0 to disable HTTPS.
- --hosts <names> or LED_STUDIO_HOSTS adds names such as a domain or VPN name.
  Use a comma between names. The default adds no names. See HOME_ENDINGS.
- --port <number> or LED_STUDIO_PORT selects the HTTP port for both pages.
  The fallback order is the Advanced page setting, the configuration file, and 8080.
- --clear-pin clears the Remote and Preset Protection PINs. The command then exits.
  A running server detects the change immediately.
- --reset-ports clears the ports from the Advanced page. The command then exits.
  Start the server again to use the default ports.

LED_STUDIO_FIND_IN is an environment variable for direct IPv4 discovery.
Set it to a private network such as 192.168.1.0/24.
Use commas between up to four private IPv4 networks, with prefixes from /20 through /32.
The Setup Wizard sends a discovery request directly to each host address.
"""
import hashlib
import hmac
import http.client
import ipaddress
import importlib.util
import json
import math
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import zipfile
import zlib
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import bulk_transfer
import logbook

HERE = os.path.dirname(os.path.abspath(__file__))


def option(name, default):
    """Read the command-line setting first, then the environment variable, then the default.
    Use --name value on the command line and LED_STUDIO_NAME in the environment.
    """
    args = sys.argv[1:]
    if "--" + name in args[:-1]:
        return args[args.index("--" + name) + 1]
    return os.environ.get("LED_STUDIO_" + name.upper(), default)


MAIN_CONFIG = option("config", os.path.join(HERE, "config.json"))
MAIN_LAYOUT = option("layout", os.path.join(HERE, "layout.json"))
MAIN_DATA = option("data", HERE)
REGISTRY = os.path.join(MAIN_DATA, "scenes.json")             # Scene IDs and names in order.
NO_WINDOW = sys.stdout is None or sys.stderr is None
if NO_WINDOW:
    # pythonw.exe and the Windows service can start without a console.
    # Use the log for messages when standard streams are absent.
    _nowhere = open(os.devnull, "w")
    sys.stdout = sys.stdout or _nowhere
    sys.stderr = sys.stderr or _nowhere
SETTINGS = os.path.join(MAIN_DATA, "server-settings.json")    # Remote PIN and accepted device sessions.
HUE_KEYS = os.path.join(MAIN_DATA, "hue-bridges.json")        # Hue Bridge pairing keys.
BUILDER = os.path.join(MAIN_DATA, "scene-builder.json")       # Scene Builder positions.
CATEGORIES = os.path.join(MAIN_DATA, "categories.json")       # Effect category assignments.
CATEGORY_DEFAULTS = os.path.join(HERE, "studio", "categories-default.json")   # Default categories for a new installation.
LOCK = threading.RLock()
SETUP_LOCK = threading.RLock()     # choose the owning scene and save as one operation, including address changes
EFFECTS_LOCK = threading.RLock()   # all scenes use the same script folder and deletion list
SCENES = []                 # Scene records with id, name, and an engine.py instance.
SCENE_ID = re.compile(r"^[a-z0-9]{1,16}$")
SYNC = {}                   # Scene ID to sync group number. Members use synchronized playback.
SYNCED_ACTIONS = ("/api/play", "/api/power", "/api/brightness", "/api/speed", "/api/playlist", "/api/transition", "/api/sleep")
SYNC_ORDER = threading.Lock()      # Set the order before background work. Release the lock before I/O.


class RecoveryError(OSError):
    """The server could not read existing data. Keep the data for recovery."""

    def __init__(self, path):
        super().__init__("Could not read %s. Check permissions or restore it from a backup." % os.path.basename(path))


def installed_data(path):
    """Use first-run defaults or migrate an earlier file format only if the file is missing."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise RecoveryError(path) from None
    if not isinstance(data, dict):
        raise RecoveryError(path)
    return data


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:     # Read a byte-order mark if a Windows editor added one.
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_dict(path):
    """Read a settings file. Return {} if the file is missing, damaged, or invalid."""
    value = read_json(path)
    return value if isinstance(value, dict) else {}


def write_json(path, value):
    """Write a new file, then replace the old file in one operation.
    On Windows, try again if another request still has the old file open.
    """
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
    for attempt in range(6):
        try:
            os.replace(path + ".tmp", path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.03)


# Scene registry

def scene_files(sid, *, create=True):
    """Return the controller, map, and data paths for a scene.
    The first scene ("main") uses the server folder for compatibility.
    Other scenes use individual folders.
    """
    if sid == "main":
        return MAIN_CONFIG, MAIN_LAYOUT, MAIN_DATA
    home = os.path.join(MAIN_DATA, "scenes", sid)
    if create:
        os.makedirs(home, exist_ok=True)
    return os.path.join(home, "config.json"), os.path.join(home, "layout.json"), home


def hue_keys(ip):
    """Return the keys for a Hue Bridge, or None if the server has no keys for it.
    The server shares keys across scenes. It omits them from pages, logs, and backups.
    """
    kept = read_dict(HUE_KEYS).get(ip)
    return kept if isinstance(kept, dict) and kept.get("key") and kept.get("client_key") else None


def hue_keep(ip, keys):
    with LOCK:
        kept = read_dict(HUE_KEYS)
        kept[ip] = {"key": str(keys["key"]), "client_key": str(keys["client_key"]), "since": time.strftime("%Y-%m-%d %H:%M:%S")}
        write_json(HUE_KEYS, kept)


def used_by(ip, apart_from):
    """Return the name of another scene that uses this address, or None."""
    for scene in SCENES:
        if scene["id"] != apart_from and any(c.ip == ip for c in scene["engine"].CONTROLLERS):
            return scene["name"]
    return None


def load_engine(scene, start=True):
    """Load and start a separate copy of engine.py for the scene."""
    config, layout, data = scene_files(scene["id"])
    spec = importlib.util.spec_from_file_location("engine_" + scene["id"], os.path.join(HERE, "engine.py"))
    engine = importlib.util.module_from_spec(spec)
    scene["syncMark"] = secrets.token_hex(8)
    engine.SCENE = {"id": scene["id"], "config": config, "layout": layout, "data": data, "alive": True,
                    "version": VERSION_SHOWN,
                    "name": lambda: scene["name"],
                    "scenes": lambda: [{"id": s["id"], "name": s["name"], "synced": in_sync(s), "group": group_of(s),
                                        "syncMark": s["syncMark"],
                                        "devices": len(s["engine"].CONTROLLERS), "away": sum(1 for c in s["engine"].CONTROLLERS if c.down)} for s in SCENES],
                    "sync_matches": lambda expected: sync_matches(scene, expected),
                    "used_by": lambda ip: used_by(ip, scene["id"]), "setup_lock": SETUP_LOCK,
                    "synced": lambda: in_sync(scene),
                    "categories": categories,
                    "effects_lock": EFFECTS_LOCK,
                    "engines": lambda: [s["engine"] for s in list(SCENES) if "engine" in s],
                    "playlist": playlist_named,
                    "playlists": playlists_shown,
                    "schedule_mark": lambda entries: schedule_mark(scene, entries),
                    "log": log,
                    "hue_keys": hue_keys,
                    "scene_mark": scene_mark,
                    "room_fps": room_fps,
                    "in_room": lambda: in_room(scene["id"]),
                    "hue_keep": hue_keep,
                    "mirror": lambda path, body: mirror(scene, path, body),
                    "sleep": lambda **args: sleep_timer(scene, **args),
                    "timer_mirror": lambda: timer_mirror(scene)}
    spec.loader.exec_module(engine)
    scene["engine"] = engine
    log('Scene "%s" (%s) loaded: %s' % (scene["name"], scene["id"], "; ".join(
        "%s at %s, %s, %d lights%s" % (c.name, c.ip, c.kind, c.leds, (" (%s)" % c.sku) if getattr(c, "sku", "") else "") for c in engine.CONTROLLERS) or "no lights set up yet"))
    if start:
        engine.start()


def save_scenes(scenes=None, sync=None):
    rows = SCENES if scenes is None else scenes
    write_json(REGISTRY, {"scenes": [{"id": s["id"], "name": s["name"]} for s in rows],
                          "sync": SYNC if sync is None else sync})


def load_scenes():
    registry = installed_data(REGISTRY)
    if registry is None:
        # Use the original single-scene files for the first scene.
        old = read_dict(os.path.join(MAIN_DATA, "remote-state.json"))
        title = old.get("title") if isinstance(old.get("title"), str) and old["title"].strip() else None
        wanted = [{"id": "main", "name": (title or "My lights").strip()[:40]}]
        saved = {}
    else:
        # A removed main scene still has files. Never run its timers as a fallback
        # for a damaged registry, or start only part of a saved sync group.
        listed = registry.get("scenes")
        if (not isinstance(listed, list) or not listed
                or any(not isinstance(s, dict) or not isinstance(s.get("id"), str)
                       or not SCENE_ID.fullmatch(s["id"]) for s in listed)
                or len({s["id"] for s in listed}) != len(listed)):
            raise RecoveryError(REGISTRY)
        wanted = [{"id": s["id"], "name": str(s.get("name") or "My lights")[:40]} for s in listed]
        saved = registry.get("sync", {})
        if isinstance(saved, list):                     # Earlier format for one sync group.
            saved = {i: 1 for i in saved if isinstance(i, str)}
        if not isinstance(saved, dict) or any(type(g) is not int or not 1 <= g <= 9 for g in saved.values()):
            raise RecoveryError(REGISTRY)
    added = []
    for scene in wanted:
        if not any(s["id"] == scene["id"] for s in SCENES):
            load_engine(scene, start=False)
            SCENES.append(scene)
            added.append(scene)
    SYNC.clear()
    SYNC.update({i: g for i, g in saved.items() if scene_named(i)})
    clocks = {}
    for scene in SCENES:
        group = group_of(scene)
        if group and scene["engine"].CONTROLLERS:
            stream = scene["engine"].STREAMER
            stream.clock = clocks.setdefault(group, stream.clock)
    KEPT["ready"] = True
    try:
        playlists()
    except RecoveryError as err:
        log(str(err))               # Keep the cache empty to permit a later read.
    for scene in added:                # Load the whole group and its clock before playback resumes.
        scene["engine"].start()


def save_setup(current, body):
    """Change an existing scene only for a complete device update or to add devices."""
    with SETUP_LOCK:
        if not current or scene_named(current["id"]) is not current:
            raise ValueError("The scene changed. Choose the lights again.")
        requested = body.get("controllers") if isinstance(body, dict) else None
        if (not isinstance(requested, list) or not requested or
                not all(isinstance(c, dict) and isinstance(c.get("ip"), str) for c in requested)):
            raise ValueError("That setup is not complete. Read the lights again.")
        ips = {c["ip"] for c in requested}
        owners = [s for s in SCENES if any(c.ip in ips for c in s["engine"].CONTROLLERS)]
        if len(owners) > 1:
            raise ValueError("These lights already belong to different scenes. Keep them separate or use Sync.")
        # Joining a scene preserves its own channel, spacing and section information.
        # The scene selected in a browser cookie may have entirely different devices.
        target = owners[0] if owners else current
        if target["engine"].setup_parts(body) is None:
            raise ValueError("That setup is not complete. Read the lights again.")
        if body.get("addTo") and (not owners or owners[0]["id"] != body["addTo"]):
            raise ValueError("The destination scene changed. Choose it again.")
        for s in SCENES:
            e = s["engine"]
            if e.STEPPING["ip"] in ips:
                raise ValueError("Finish testing the Govee light before saving.")
            for item in body["controllers"]:
                for c in e.CONTROLLERS:
                    if item.get("hardware") and e.hardware_key(c) == item["hardware"] and c.ip != item["ip"]:
                        raise ValueError("This controller is already set up at another address. Refresh its connection first.")
        name = str(body.get("name") or "").strip()[:40]
        new = not owners and bool(target["engine"].CONTROLLERS)
        if new:
            target = {"id": secrets.token_hex(4), "name": name or "My lights"}
            load_engine(target, start=False)
        engine = target["engine"]
        register = new or (name and target["name"] != name and not body.get("addTo"))

        def register_scene():
            proposed = SCENES + [target] if new else SCENES
            save_scenes([dict(s, name=name) if s is target and name else s for s in proposed])

        try:
            saved = engine.setup_save(body, register_scene if register else None)
        except engine.StudioError as err:
            raise ValueError(str(err)) from err
        with LOCK:
            if register:
                if name:
                    target["name"] = name
                if new:
                    SCENES.append(target)
            others = partners(target)
            if others and engine.STREAMER.clock is not others[0]["engine"].STREAMER.clock:
                engine.STREAMER.clock = others[0]["engine"].STREAMER.clock
                save_group_speed(target, target)
        if new:
            engine.start()
        return dict(saved, name=target["name"])


def scene_named(sid):
    return next((s for s in SCENES if s["id"] == sid), None)


def scene_list(current):
    out = []
    for s in SCENES:
        controllers = s["engine"].CONTROLLERS
        out.append({"id": s["id"], "name": s["name"], "leds": sum(c.leds for c in controllers),
                    "controllers": [c.name for c in controllers], "setup": bool(controllers), "synced": in_sync(s),
                    "group": group_of(s), "with": [o["name"] for o in partners(s)],
                    "away": sum(1 for c in controllers if c.down),          # Number of offline devices.
                    "playing": s["engine"].now_playing(),                   # Stream state for the Sync and Playlists pages.
                    "maps": s["engine"].map_choices(),                      # Available maps for the Devices page.
                    "frameRates": s["engine"].frame_rates(),
                    "devices": [{"name": c.name, "ip": c.ip, "target": s["engine"].member_key(c), "leds": c.leds,
                                 "kind": "RGBW" if c.bytes_per_led == 4 else "RGB", "type": c.kind, "model": getattr(c, "sku", "") or "", "spacing": s["engine"].spacing_of(c), "per": s["engine"].leds_per_section(c), "shaped": s["engine"].has_shape(c), "online": not c.down}
                                for c in controllers]})
    return {"scenes": out, "current": current, "version": VERSION_SHOWN}


# Scene Builder
# These positions apply to the Studio view. They do not change playback or the devices.

PLACE_LIMITS = {"x": (-50, 50), "y": (-50, 50), "z": (-50, 50), "rx": (-360, 360), "ry": (-360, 360), "rz": (-360, 360),
                "size": (0.05, 20), "tall": (0.02, 6)}
GRID_STEPS = (0.1, 0.25, 0.5, 1)


def tidy_place(value):
    """Return a valid scene position, rotation in degrees, and size, or None."""
    if not isinstance(value, dict):
        return None
    out = {}
    for key, (low, high) in PLACE_LIMITS.items():
        n = value.get(key)
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n != n or not low <= n <= high:
            return None
        out[key] = round(float(n), 4)
    return out


BEND_POINTS, BEND_REACH = 16, 500       # Use the MOST_POINTS and REACH limits from studio/js/builder.js.


def tidy_bend(value):
    """Return the path of a string in the Scene Builder, or None if the path is invalid.
    Use 2 to 16 points with x, height, and depth in meters from the center of the string.
    """
    if not isinstance(value, list) or not 2 <= len(value) <= BEND_POINTS:
        return None
    path = []
    for point in value:
        if not isinstance(point, list) or len(point) != 3:
            return None
        if any(isinstance(n, bool) or not isinstance(n, (int, float)) or n != n or not -BEND_REACH <= n <= BEND_REACH for n in point):
            return None
        path.append([round(float(n), 4) for n in point])
    return path


def builder_bends(source):
    """Return string paths for existing scenes in the current or saved arrangement."""
    bends = source.get("bends") if isinstance(source.get("bends"), dict) else {}
    out = {}
    for s in SCENES:
        path = tidy_bend(bends.get(s["id"]))
        if path:
            out[s["id"]] = path
    return out


def builder_data():
    """Load the Scene Builder file if it exists. Do not add removed devices after a read error."""
    try:
        with open(BUILDER, encoding="utf-8-sig") as f:
            saved = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    if (not isinstance(saved, dict) or not isinstance(saved.get("out", []), list)
            or not all(isinstance(sid, str) for sid in saved.get("out", []))
            or not isinstance(saved.get("objects", {}), dict) or not isinstance(saved.get("bends", {}), dict)):
        return None
    return saved


def in_room(sid):
    saved = builder_data()
    return saved is not None and sid not in saved.get("out", [])


def builder(saved=None):
    if saved is None:
        saved = builder_data() or {}
    places = saved.get("objects") if isinstance(saved.get("objects"), dict) else {}
    objects = {}
    for s in SCENES:
        place = tidy_place(places.get(s["id"]))
        if place:
            objects[s["id"]] = place
    # "out" lists excluded scenes. Keep their positions for later use.
    # Exclude them from the view and full-scene effects until the user adds them again.
    left = saved.get("out") if isinstance(saved.get("out"), list) else []
    kept = builder_kept(saved)
    grid, current = saved.get("grid"), saved.get("current")
    current = current if isinstance(current, str) and current in kept else ""
    out = [s["id"] for s in SCENES if s["id"] in left]
    bends = builder_bends(saved)
    return {"objects": objects, "grid": grid if isinstance(grid, (int, float)) and not isinstance(grid, bool) and grid in GRID_STEPS else 0.5,
            "snap": saved.get("snap") is not False, "out": out, "bends": bends,
            "saved": sorted(kept, key=str.lower), "current": current,
            "unsaved": builder_unsaved(kept.get(current), objects, out, bends)}


def builder_unsaved(scene, objects, out, bends):
    """Check whether the current arrangement has changes that a load would discard.
    Compare it with the arrangement in scene. Without a saved arrangement, any placement counts as a change.
    """
    if scene is None:
        return bool(objects or out or bends)
    places = scene.get("objects") if isinstance(scene.get("objects"), dict) else {}
    for sid in builder_scene_ids(scene):
        if objects.get(sid) != tidy_place(places.get(sid)):
            return True
    was_out = scene.get("out") if isinstance(scene.get("out"), list) else []
    return sorted(s for s in was_out if isinstance(s, str) and scene_named(s)) != sorted(out) or builder_bends(scene) != bends


# The same file stores the current arrangement and named arrangements.
# Each named arrangement records the positions and excluded scenes. A load makes that arrangement active.
MOST_KEPT = 40


def builder_kept(saved):
    kept = saved.get("saved")
    return {k: v for k, v in kept.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(kept, dict) else {}


def builder_name(value):
    name = " ".join(value.split())[:40] if isinstance(value, str) else ""
    return name or None


def builder_scene_ids(saved):
    # Old saves did not record membership. Missing placements in them use the defaults.
    ids = saved.get("scenes")
    return {s["id"] for s in SCENES if not isinstance(ids, list) or s["id"] in ids}


def builder_action(body):
    """Save, load, or delete a named arrangement.
    Return None for an unrelated request. Return an error or an empty string for a supported request.
    """
    asked = [k for k in ("keep", "load", "forget") if k in body]
    if not asked:
        return None
    name = builder_name(body[asked[0]])
    if len(asked) != 1 or not name:
        return "Give the scene a name."
    with LOCK:
        saved = read_dict(BUILDER)
        kept, now = builder_kept(saved), builder()
        if asked[0] == "keep":
            if name not in kept and len(kept) >= MOST_KEPT:
                return "That is as many scenes as can be kept. Delete one first."
            kept[name] = {"objects": now["objects"], "out": now["out"], "bends": now["bends"],
                          "scenes": [s["id"] for s in SCENES]}
            saved["current"] = name
        elif name not in kept:
            return "There is no saved scene of that name."
        elif asked[0] == "forget":
            del kept[name]
        else:
            # Keep positions of lights added after the save. Omit removed lights.
            places = kept[name].get("objects") if isinstance(kept[name].get("objects"), dict) else {}
            members = builder_scene_ids(kept[name])
            objects = {sid: place for sid, place in now["objects"].items() if sid not in members}
            for sid in members:
                place = tidy_place(places.get(sid))
                if place:
                    objects[sid] = place
            out = kept[name].get("out") if isinstance(kept[name].get("out"), list) else []
            saved["objects"], saved["out"], saved["current"] = objects, sorted(s for s in out if scene_named(s)), name
            saved["bends"] = builder_bends(kept[name])
        saved["saved"] = kept
        write_json(BUILDER, saved)
    return ""


def room_fps(saved=None):
    if saved is None:
        saved = builder_data() or {}
    rates = [s["engine"].render_fps() for s in SCENES if s["id"] not in saved.get("out", [])]
    return max((rate for rate in rates if rate), default=None)


def scene_mark():
    """Return a fingerprint of the scene maps and their Scene Builder positions.
    A full-scene design stores the fingerprint so Studio can detect when it needs a new render.
    """
    mark = hashlib.sha1()
    for s in SCENES:
        mark.update(s["id"].encode("utf-8"))
        engine = s.get("engine")
        if engine:
            # Spacing and the order of equally sized devices also affect the room's geometry.
            mark.update(json.dumps([(engine.member_key(c), engine.spacing_of(c)) for c in engine.CONTROLLERS]).encode())
        try:
            with open(scene_files(s["id"])[1], "rb") as f:
                mark.update(f.read())
        except OSError:
            pass
    saved = builder_data()
    if saved is None:
        return ""
    built = builder(saved)
    rate = room_fps(built)
    if rate:
        mark.update(("live:%d" % rate).encode())
    mark.update(json.dumps([built["objects"], built["out"], built["bends"]], sort_keys=True).encode("utf-8"))
    return mark.hexdigest()[:16]


def room_snapshot(current):
    """Use one snapshot for the drawing and its revision, including during a map change."""
    before = scene_mark()
    data = builder_data()
    if not before or data is None:
        return None
    result = scene_list(current)
    saved = builder(data)
    layouts = {}
    for row in result["scenes"]:
        if row["setup"] and row["id"] not in saved["out"]:
            scene = scene_named(row["id"])
            layout = scene["engine"].layout_snapshot() if scene else None
            if not layout or layout["ledCount"] != row["leds"]:
                return None
            layouts[row["id"]] = layout
    if before != scene_mark():
        return None
    return dict(result, builder=saved, layouts=layouts, revision=before)


def save_builder(body):
    """Save the positions from the Scene Builder for the specified scenes only.
    This prevents concurrent browser pages from overwriting each other's changes.
    Return an error or None if the save completes.
    """
    if builder_data() is None:
        return "The saved scene could not be read. Check the file before saving."
    done = builder_action(body)
    if done is not None:
        return done or None
    places = body.get("objects")
    grid = body.get("grid")
    if (not isinstance(places, dict) or isinstance(grid, bool) or not isinstance(grid, (int, float)) or grid not in GRID_STEPS
            or not isinstance(body.get("snap"), bool)):
        return "Bad request."
    leaving = body.get("out", {})
    if not isinstance(leaving, dict) or not all(isinstance(v, bool) and scene_named(k) for k, v in leaving.items()):
        return "Bad request."
    bending = body.get("bends", {})
    if not isinstance(bending, dict) or not all(scene_named(k) and (v is None or tidy_bend(v)) for k, v in bending.items()):
        return "Bad request."
    with LOCK:
        built = builder()
        objects, out, bends = built["objects"], set(built["out"]), built["bends"]
        for sid, path in bending.items():
            if path is None:
                bends.pop(sid, None)                # Restore the straight path.
            else:
                bends[sid] = tidy_bend(path)
        for sid, value in places.items():
            place = tidy_place(value)
            if place is None or not scene_named(sid):
                return "Bad request."
            objects[sid] = place
        for sid, gone in leaving.items():
            (out.add if gone else out.discard)(sid)
        saved = read_dict(BUILDER)
        saved.update({"objects": objects, "grid": body["grid"], "snap": body["snap"], "out": sorted(out), "bends": bends})
        write_json(BUILDER, saved)
    return None


# Scene synchronization
# Each scene uses the recording for its own lights.
# Apply playback selections to every member. Use the shared clock to select frames.

def group_of(scene):
    """Return the sync group number for the scene, or 0 if it has no group."""
    return SYNC.get(scene["id"], 0)


def partners(scene):
    """Return the other scenes with lights in the same sync group."""
    group = group_of(scene)
    return [s for s in SCENES if group and s is not scene and group_of(s) == group and s["engine"].CONTROLLERS]


def in_sync(scene):
    return bool(scene["engine"].CONTROLLERS and partners(scene))


def sync_matches(target, expected):
    """Hold SETUP_LOCK while you check the source and destination of a Remote save.
    Check if a scene left the group and then joined it again.
    """
    if not isinstance(expected, dict):
        return False
    source = scene_named(expected.get("from"))
    return bool(source and source is not target and scene_named(target["id"]) is target
                and source["engine"].CONTROLLERS and target["engine"].CONTROLLERS
                and group_of(source) and group_of(source) == group_of(target) == expected.get("group")
                and source["syncMark"] == expected.get("source") and target["syncMark"] == expected.get("target"))


def sync_problem(scene, member, message):
    # A follower can answer after the initiating request. Keep the warning through the next few phone polls.
    problem = "%s: %s" % (member["name"], message)
    scene["engine"].SCENE["sync_problem"] = (time.monotonic() + 20, problem)
    log("Sync action skipped on " + problem)


def save_group_speed(scene, other):
    # Called with SETUP_LOCK held. Save before a member can leave the group.
    # Replaying slider changes on background threads could rewind a newer change.
    engine = other["engine"]
    try:
        engine.remember(speed=engine.STREAMER.speed)
    except OSError:
        sync_problem(scene, other, "Could not save this change.")


def reserve_action(scene, path, source=None, observe=False, stop=False):
    """Call this function with SYNC_ORDER held. Check again under the scene's ACTION lock after a slow lookup.
    A playback command replaces an earlier playback command.
    A brightness change keeps a pending playback command active.
    """
    key = "playback" if path in ("/api/play", "/api/power", "/api/playlist") else path
    commands = scene.setdefault("commands", {})
    if not observe:
        commands[key] = object()
    ticket = commands.get(key)
    if stop:
        commands["off"] = ticket
    pending_off = commands.get("off")
    source_commands = source.setdefault("commands", {}) if source else None
    group = group_of(scene)
    lights = scene["engine"].CONTROLLERS

    def current(*, started=False):
        # A later selection can fail (deleted design, broken recording, empty list).
        # Only a successful start, still under ACTION, retires an earlier stop.
        if started:
            if pending_off is not None:
                with SYNC_ORDER:
                    if commands.get("off") is pending_off:
                        commands.pop("off")
            return
        # No registry lock here: the server can be waiting for this scene to stop.
        return (scene.get("commands") is commands and commands.get("off" if stop else key) is ticket
                and scene_named(scene["id"]) is scene and group_of(scene) == group
                and scene["engine"].CONTROLLERS is lights and scene["engine"].SCENE.get("alive")
                and (not source or (source.get("commands") is source_commands and group_of(source) == group
                                    and scene_named(source["id"]) is source and bool(source["engine"].CONTROLLERS))))
    return current


def timer_mirror(scene):
    # A timer may spend time looking up a playlist or checking the library. Observe
    # the existing order first, without cancelling a valid command for a missing item.
    with SYNC_ORDER:
        waiting = [reserve_action(scene, "/api/play", observe=True)]
        waiting += [reserve_action(s, "/api/play", scene, observe=True) for s in partners(scene)]
    return lambda path, body: mirror(scene, path, body, waiting)


def mirror(scene, path, body, waiting=None):
    """Repeat the last action on the other scenes in the same sync group."""
    if path not in SYNCED_ACTIONS or not scene["engine"].CONTROLLERS:
        return
    if path == "/api/speed":
        for other in partners(scene):
            save_group_speed(scene, other)
        return
    with SYNC_ORDER:
        if waiting and (len(waiting) != 1 + len(partners(scene)) or not all(check() for check in waiting)):
            return
        stop = path == "/api/power" and body.get("on") is False
        local = reserve_action(scene, path, stop=stop)
        followers = [(s, reserve_action(s, path, scene, stop=stop)) for s in partners(scene)]
        if path == "/api/sleep":
            # One write for the whole group, including cancellation. A later
            # sleep command on any member supersedes this one.
            return lambda: local() and all(check() for _, check in followers)
    if path == "/api/play" and "library" not in body and isinstance(body.get("id"), str):
        # Older pages didn't distinguish a design missing on a follower from a controller movie.
        engine = scene["engine"]
        if engine.DESIGN_ID.fullmatch(body["id"]):
            body = dict(body, library=os.path.isfile(os.path.join(engine.LIBRARY, body["id"] + ".bin")))

    def repeat(other, current):
        if not current():
            return
        try:
            problems = other["engine"].apply_action(path, body, current=current)
            if problems and current():
                sync_problem(scene, other, problems[0])
        except OSError:
            sync_problem(scene, other, "Could not save this change.")

    for other, current in followers:
        log('In sync: "%s" repeats %s %s from "%s"' % (other["name"], path, logbook.safe(body), scene["name"]), True)
        threading.Thread(target=repeat, args=(other, current), daemon=True).start()
    return local


def sleep_timer(scene, *, minutes=None, current=None, expired=None):
    """Use one deadline for a synchronized sleep timer.
    Only the first timer to claim the deadline sends Off.
    """
    with SETUP_LOCK, LOCK, ExitStack() as locks:
        if (scene_named(scene["id"]) is not scene or not scene["engine"].SCENE["alive"]
                or (current and not current())):
            return
        engines = [scene["engine"]] + [s["engine"] for s in partners(scene)]
        changes = []
        claims = []
        if expired is None:
            deadline = time.time() + minutes * 60 if minutes else 0
            token = secrets.token_hex(8) if minutes else None
        else:
            deadline, token = 0, None
        for engine in engines:
            locks.enter_context(engine.MEMORY_LOCK)
            try:
                old = installed_data(engine.MEMORY) or {}
            except RecoveryError as err:
                if expired is None or engine is engines[0]:
                    raise
                log(str(err))
                continue
            if expired is not None:
                when, ident = expired
                # Before shared deadlines, each follower set its own clock a
                # fraction later. Only coalesce old timers in the same clock tick.
                due = old.get("sleep_at", 0)
                if engine is engines[0] and (due, old.get("sleep_id")) != expired:
                    return                      # The timer changed after the poll.
                if (old.get("sleep_id") != ident or not isinstance(due, (float, int))
                        or (due != when and (ident or abs(due - when) > 5))):
                    continue
                claims.append((engine, (due, ident)))
            changes.append((engine.MEMORY, old, dict(old, sleep_at=deadline, sleep_id=token)))
        consumed = expired is not None and any(e.SCENE.get("spent_sleep") == event for e, event in claims)
        try:
            write_changes(changes)
        except OSError:
            if expired is None:
                raise
            # A full disk must not keep the lights on. Retry persistence on
            # later clock ticks without sending a second Off in this process.
            for engine, event in claims:
                engine.SCENE["spent_sleep"] = event
            if not consumed:
                log("Could not clear the sleep timer on disk. Check disk space and permissions.")
        else:
            for engine in engines:
                engine.SCENE.pop("spent_sleep", None)
        if expired is not None and not consumed:
            return mirror(scene, "/api/power", {"on": False})


def set_sync(scene_id, group):
    """Set the scene's sync group from 1 to 9, or use 0 for no group.
    A scene that joins a group uses the current group playback.
    """
    with SETUP_LOCK, LOCK:
        scene = scene_named(scene_id)
        if not scene or not isinstance(group, int) or isinstance(group, bool) or not 0 <= group <= 9:
            return "Bad request."
        proposed = dict(SYNC)
        if group:
            proposed[scene_id] = group
        else:
            proposed.pop(scene_id, None)
        save_scenes(sync=proposed)
        with SYNC_ORDER:
            if group:
                SYNC[scene_id] = group
            else:
                SYNC.pop(scene_id, None)
            scene["commands"] = {}   # A member that leaves and joins again cancels old requests.
            scene["syncMark"] = secrets.token_hex(8)
            others = partners(scene)
            if others:
                transition = reserve_action(scene, "/api/transition", others[0])
                playback = reserve_action(scene, "/api/play", others[0])
        stream = scene["engine"].STREAMER
        if not others or not scene["engine"].CONTROLLERS:
            stream.leave_group()
            return None
        lead, follow = others[0]["engine"], scene["engine"].apply_action
        stream.clock = lead.STREAMER.clock
        save_group_speed(scene, scene)
        steps = [("/api/transition", {"type": lead.STREAMER.transition}, transition)]
        playing = lead.STREAMER.current if lead.STREAMER.alive() else None
        if playing and lead.STREAMER.playlist:
            which = lead.saved_playlist()["list"]
            named = playlist_named(which) if which else None
            if named:
                if list(dict.fromkeys(named["ids"])) != lead.STREAMER.playlist:
                    # A solo player could have omitted unavailable effects before this group formed.
                    replay(lambda uid: uid == which, [others[0]])
                steps.append(("/api/playlist", {"list": which, "on": True}, playback))
            else:
                steps.append(("/api/playlist", {"ids": list(lead.STREAMER.playlist), "seconds": int(lead.STREAMER.seconds), "on": True}, playback))
        elif playing and lead.DESIGN_ID.match(playing):
            steps.append(("/api/play", {"id": playing, "library": True}, playback))

        def fall_in():
            for path, body, current in steps:
                if not current():
                    continue
                try:
                    problems = follow(path, body, current=current)
                except OSError:
                    problems = ["Could not save this change."]
                if problems and current():
                    sync_problem(scene, scene, problems[0])
        threading.Thread(target=fall_in, daemon=True).start()
    return None


def change_scenes(body):
    """Rename or remove a scene. Keep the files of a removed scene on disk.
    If the last scene is removed, create an empty scene with no lights.
    """
    with SETUP_LOCK, LOCK:
        if isinstance(body.get("rename"), str):
            scene, name = scene_named(body["rename"]), str(body.get("name") or "").strip()[:40]
            if not scene or not name:
                return "Give the scene a name."
            save_scenes([dict(s, name=name) if s is scene else s for s in SCENES])
            scene["name"] = name
        elif isinstance(body.get("remove"), str):
            scene = scene_named(body["remove"])
            if not scene:
                return "That scene is not there any more."
            remaining = [s for s in SCENES if s is not scene]
            if not remaining:
                if not scene["engine"].CONTROLLERS:
                    return "This scene has no lights yet, so there is nothing to remove."
                fresh = {"id": secrets.token_hex(4), "name": "My lights"}
                load_engine(fresh, start=False)
                remaining.append(fresh)
            save_scenes(remaining, {key: g for key, g in SYNC.items() if key != scene["id"]})
            replacing = len(SCENES) == 1
            scene["engine"].STREAMER.leave_group()
            SCENES[:] = remaining
            SYNC.pop(scene["id"], None)
            scene["engine"].stop()
            if replacing:
                fresh["engine"].start()
        else:
            return "Bad request."
    return None


# Server log
# The server writes startup, changes, refusals, failures, device connection changes, and browser errors.
# It also records console output and tracebacks.
# The log uses up to three files of one megabyte each in <data>/logs/.
# Download the problem report from Advanced. Request records omit body data and PINs.

with open(os.path.join(HERE, "release.txt"), encoding="utf-8") as release_file:
    release = re.fullmatch(r"v((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))", release_file.read().strip())
if release is None:
    raise ValueError("Invalid release tag in release.txt")
VERSION_SHOWN = release.group(1)
LOG_DIR = os.path.join(os.path.abspath(MAIN_DATA), "logs")
LOG_FILE = os.path.join(LOG_DIR, "led-studio.log")
LOG_LIMIT = 1024 * 1024
LOG_LOCK = threading.Lock()
LOG = {"file": None, "size": 0, "detail": False, "started": time.time()}
LEGACY_MOBILE_LOG = re.compile(r"(?im)^.*?/api/mobile\b.*? with .*$")
PAGE_NOTES = {}                 # Per-address window start and count of page errors.


def one_line(text, limit=600):
    """Make external text safe to write on one log line."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text))[:limit].strip()


def log(text, detail=False, where=None):
    """Write the time, source location, and text to the log.
    The source location uses file.function:line. Include the thread name for a background thread.
    Write detail=True entries only while Detailed logging is on.
    """
    if LOG["file"] is None or (detail and not LOG["detail"]):
        return
    now = time.time()
    place, who = where or logbook.where(1), logbook.thread()
    lines = str(text).rstrip().split("\n")
    entry = "%s.%03d [%s%s] %s%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), int(now * 1000) % 1000, place, " " + who if who else "",
                                    lines[0], "".join("\n    " + more for more in lines[1:]))
    with LOG_LOCK:
        try:
            LOG["file"].write(entry)
            LOG["size"] += len(entry.encode("utf-8", "replace"))
            if LOG["size"] > LOG_LIMIT * (4 if LOG["detail"] else 1):      # On rotation, move the current file to .1 and .1 to .2. Remove the previous .2.
                LOG["file"].close()
                for older, newer in ((".1.log", ".2.log"), (".log", ".1.log")):
                    if os.path.exists(LOG_FILE[:-4] + older):
                        os.replace(LOG_FILE[:-4] + older, LOG_FILE[:-4] + newer)
                LOG["file"], LOG["size"] = open(LOG_FILE, "a", buffering=1, encoding="utf-8", errors="replace"), 0
        except (OSError, ValueError):
            pass


def read_live_log(cursor):
    """Return complete lines and a byte cursor, following the server's rotated files."""
    identity, offset = cursor if cursor is not None else (None, 0)
    blocks = []
    with LOG_LOCK, open(LOG_FILE, "rb") as current:
        stat = os.fstat(current.fileno())
        current_id = (stat.st_dev, stat.st_ino)
        if cursor is None and stat.st_size > 64 * 1024:
            current.seek(stat.st_size - 64 * 1024 - 1)
            current.readline()                         # Skip any line crossing the tail boundary.
            offset = current.tell()
        elif identity is not None and identity != current_id:
            # Hold the writer lock while opening files so rotation can also rename them on Windows.
            found = False
            for suffix in (".2.log", ".1.log"):
                try:
                    with open(LOG_FILE[:-4] + suffix, "rb") as rotated:
                        old = os.fstat(rotated.fileno())
                        if (old.st_dev, old.st_ino) == identity:
                            rotated.seek(offset)
                            found = True
                        if found:
                            blocks.append(rotated.read())
                except FileNotFoundError:
                    continue
            offset = 0
        elif stat.st_size < offset:
            offset = 0
        current.seek(offset)
        data = current.read()
        complete = data.rfind(b"\n") + 1
        blocks.append(data[:complete])
    lines = (LEGACY_MOBILE_LOG.sub("[mobile settings omitted]", line.decode("utf-8", "replace").removesuffix("\r"))
             for block in blocks for line in block.split(b"\n")[:-1])
    return (current_id, offset + complete), lines


class Printed:
    """Copy console output to the log and the original console.
    Python writes errors that have no exception handler to the console.
    """

    def __init__(self, stream):
        self.stream, self.rest, self.lock = stream, "", threading.Lock()

    def write(self, text):
        try:
            self.stream.write(text)
        except Exception:
            pass
        with self.lock:
            *whole, self.rest = (self.rest + text).split("\n")
        for line in whole:
            if line.strip():
                log(line.rstrip(), where="printed")
        return len(text)

    def flush(self):
        try:
            self.stream.flush()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self.stream, name)


def open_log():
    """Start the log and copy subsequent console output to it."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        LOG["file"] = open(LOG_FILE, "a", buffering=1, encoding="utf-8", errors="replace")
        LOG["size"] = os.path.getsize(LOG_FILE)
    except OSError:
        LOG["file"] = None                              # Continue without a log file if the server cannot open it.
        return
    set_detail(True)            # Keep full error details for later problem reports.
    sys.stdout, sys.stderr = Printed(sys.stdout), Printed(sys.stderr)
    log("---------- LED Studio %s starting ----------" % VERSION_SHOWN)
    log("System: %s; Python %s (%s); %s" % (platform.platform(), sys.version.split()[0], sys.executable, "started without a window" if NO_WINDOW else "started with somewhere to print"))
    log("Program folder: %s; data folder: %s; detailed logging %s" % (HERE, os.path.abspath(MAIN_DATA), "on" if LOG["detail"] else "off"))
    log("Started as: %s; time zone %s; process %d" % (" ".join(logbook.safe_path(a, 120) for a in sys.argv[1:]) or "(no options)", "/".join(time.tzname), os.getpid()))
    # Write the full traceback and thread name for an unhandled thread error.
    def uncaught(kind, value, trace, thread=None):
        log("An error nothing dealt with%s:\n%s" % (" in thread %s" % thread.name if thread is not None else "", "".join(traceback.format_exception(kind, value, trace)).rstrip()),
            where="uncaught")
    sys.excepthook = uncaught
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda a: uncaught(a.exc_type, a.exc_value, a.exc_traceback, a.thread)
    # Hue and Govee use these functions to log controller messages in Detailed logging mode.
    for name in ("hue", "govee"):
        try:
            __import__(name).TRACE = (lambda label: lambda text: log(text, True, label))(name)
        except Exception:
            pass


def set_detail(on):
    """Set Detailed logging for function calls and controller messages."""
    LOG["detail"] = logbook.STATE["detail"] = bool(on)


def note_page(handler, body, studio):
    """Log a browser report of a page error. Limit each address to 20 reports per minute."""
    ip, now = handler.client_address[0], time.time()
    with LOG_LOCK:
        if len(PAGE_NOTES) > 500:
            PAGE_NOTES.clear()
        began, count = PAGE_NOTES.get(ip, (now, 0))
        if now - began > 60:
            began, count = now, 0
        PAGE_NOTES[ip] = (began, count + 1)
    if count < 20:
        text = "Page %s in %s, on %s: %s%s%s | browser: %s" % (
            one_line(body.get("kind") or "error", 40), "LED Studio" if studio else "the Remote", ip, one_line(body.get("message") or "", 600),
            (" | at " + one_line(body["where"], 400)) if body.get("where") else "",
            (" | on its %s page" % one_line(body["page"], 40)) if body.get("page") else "", one_line(handler.headers.get("User-Agent") or "?", 160))
        if body.get("stack"):
            text += "\n" + "\n".join(one_line(line, 300) for line in str(body["stack"]).split("\n")[:12])
        if body.get("trail"):                           # Recent requests and controls, oldest first.
            text += "\nbefore that: " + one_line(body["trail"], 1500)
        log(text, where="page")


def tail(path, most):
    """Read a maximum number of bytes from the end of a text file.
    Start at the first complete line in that range.
    """
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - most))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return text if size <= most else text.split("\n", 1)[-1]


def report():
    """Create a diagnostic report with installation data, scenes, devices, and logs.
    Report whether each PIN is set. Omit the PIN values.
    """
    up = int(time.time() - LOG["started"])
    pin = pin_record()
    try:
        effects = len([n for n in os.listdir(os.path.join(HERE, "studio", "my-effects")) if n.endswith(".js")])
    except OSError:
        effects = 0
    lines = ["LED Studio problem report", "Made " + time.strftime("%Y-%m-%d %H:%M:%S"), "",
             "This file lists your lights and computers by name and by their addresses on your home network, and what",
             "the server has been doing. It holds no PINs and no passwords.", "",
             "== This installation ==",
             "LED Studio %s (%s)" % (VERSION_SHOWN, Front.server_version),
             "System: %s; Python %s" % (platform.platform(), sys.version.split()[0]),
             "Running for %d h %d min, %s" % (up // 3600, up % 3600 // 60, "started without a window" if NO_WINDOW else "started with somewhere to print"),
             "Program folder: %s" % HERE, "Data folder: %s" % os.path.abspath(MAIN_DATA),
             "Ports: the Remote on %s, LED Studio on %s%s" % (PORTS["remote"], PORTS["studio"], " (fixed with --port)" if FIXED_PORT is not None else ""),
             "Secure port (https, for the camera): %s" % (SECURE["port"] or "none: " + (SECURE["why"] or "not opened")),
             "PIN: %s; Preset Protection: %s; detailed logging: %s" % (
                 ("on, also for LED Studio" if pin.get("studio") else "on, for the Remote") if pin else "off",
                 "on" if protect_record() else "off", "on" if LOG["detail"] else "off"),
             "Effects in my-effects: %d; categories: %s" % (effects, ", ".join(categories()["categories"]) or "none"),
             "Hue bridges this server has been let in to: %s" % (", ".join(sorted(read_dict(HUE_KEYS))) or "none"),
             "", "== Scenes =="]
    for s in list(SCENES):
        try:
            lines += s["engine"].report() + ["sync group: %s" % (group_of(s) or "none"), ""]
        except Exception as e:
            lines += ['"%s" (%s): could not be described (%s: %s)' % (s["name"], s["id"], e.__class__.__name__, e), ""]
    for title, part in (("Server settings", report_settings), ("The Scene Builder", report_builder), ("This computer", report_machine),
                        ("Files in the data folder", report_files)):
        try:
            lines += ["== %s ==" % title] + part() + [""]
        except Exception as e:
            lines += ["== %s ==" % title, "could not be described (%s: %s)" % (e.__class__.__name__, e), ""]
    setup = tail(os.path.join(LOG_DIR, "setup.log"), 60000)
    if setup:
        lines += ["== The Windows setup program (logs/setup.log) ==", setup.rstrip(), ""]
    lines += ["== The log, oldest first ==",
              "Each line: the time, [where in the program it was written from, and the thread if not the main one], then what happened.",
              "With Detailed logging on there is also: every request (and how long it took), each function as it starts (->) and",
              "ends (<-), and every message to and from the lights."]
    room = 1500000
    kept = []
    for name in (".log", ".1.log", ".2.log"):           # Read the newest log first until the size limit.
        part = tail(LOG_FILE[:-4] + name, room)
        if part:
            # Older versions included the current PIN on mobile settings changes.
            # A report can include rotated files created before this fix.
            kept.insert(0, LEGACY_MOBILE_LOG.sub("[mobile settings omitted]", part.rstrip()))
            room -= len(part)
        if room <= 0:
            break
    return "\n".join(lines + (kept or ["(nothing has been written yet)"])) + "\n"


def report_settings():
    """Return the server settings without secret values."""
    stored = settings()
    out = ["%s: %s" % (k, "(set)" if k in ("pin", "protect") and stored[k] else "%d devices remembered" % len(stored[k]) if k == "sessions" and isinstance(stored[k], dict)
                       else logbook.safe(stored[k], 200)) for k in sorted(stored)]
    registry = read_dict(REGISTRY)
    out.append("scenes: %s" % ", ".join('"%s" (%s)' % (s["name"], s["id"]) for s in SCENES))
    out.append("sync groups: %s" % (logbook.safe(registry.get("sync") or {}, 300)))
    kept = categories()
    out.append("categories: %s; effects sorted into them: %d" % (", ".join(kept["categories"]) or "none", len(kept["effects"])))
    out.append("playlists: %s" % ("; ".join("%s (%s, every %d s)" % (p["name"], ("follows " + p["category"]) if p["category"] else "%d effects" % len(p["effects"]), p["seconds"])
                                            for p in playlists()) or "none"))
    return out


def report_builder():
    built = builder()
    out = ["scene in use: %s%s; kept scenes: %s; grid %s, snap %s" % (built["current"] or "(not kept under a name)", ", with changes not kept" if built["unsaved"] else "",
                                                                     ", ".join(built["saved"]) or "none", built["grid"], "on" if built["snap"] else "off")]
    for s in SCENES:
        place, bend = built["objects"].get(s["id"]), built["bends"].get(s["id"])
        out.append('"%s" (%s): %s%s%s' % (s["name"], s["id"], logbook.safe(place, 300) if place else "where it starts (never moved)",
                                         "; bent, %d points" % len(bend) if bend else "", "; taken out of the scene" if s["id"] in built["out"] else ""))
    return out


def report_machine():
    out = ["Python: %s at %s" % (sys.version.replace("\n", " "), sys.executable)]
    clock = time.get_clock_info("perf_counter")
    out.append("Playback clock: %s, resolution %.3g ms" % (clock.implementation, clock.resolution * 1000))
    try:
        import ssl
        out.append("Secure connections: %s" % ssl.OPENSSL_VERSION)
    except ImportError:
        out.append("Secure connections: this Python has none (Hue bridges cannot be used)")
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))            # Get the local address without sending a packet.
        out.append("This computer's address on the home network: %s" % probe.getsockname()[0])
        probe.close()
    except OSError as e:
        out.append("This computer's address on the home network: not known (%s)" % e.__class__.__name__)
    try:
        import shutil
        free = shutil.disk_usage(os.path.abspath(MAIN_DATA)).free
        out.append("Free space where the data is kept: %.1f GB" % (free / 1e9))
    except OSError:
        pass
    out.append("Time here: %s, time zone %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), "/".join(time.tzname)))
    try:
        import catalog
        data = catalog.load()
        out.append("Model info database: %d models, %d families" % (len(data["models"]), len(data["families"])))
    except Exception as e:
        out.append("Model info database: could not be read (%s)" % e.__class__.__name__)
    alive = sorted(t.name for t in threading.enumerate())
    out.append("Threads running: %d (%s)" % (len(alive), ", ".join(alive[:40]) + (", ..." if len(alive) > 40 else "")))
    return out


def report_files(most=260):
    """List files in the data folder with their sizes and modification times. Omit file contents."""
    root, out = os.path.abspath(MAIN_DATA), []
    for folder, folders, files in os.walk(root):
        depth = os.path.relpath(folder, root).count(os.sep) + (0 if folder == root else 1)
        folders[:] = sorted(d for d in folders if depth < 3 and d not in ("__pycache__", "studio", "runtime", "node_modules", ".git"))
        shown = sorted(files)
        if os.path.basename(folder) in ("library", "previews", "layout-backups", "setup-backups") or folder == os.path.join(HERE, "studio"):
            size = 0
            for name in shown:
                try:
                    size += os.path.getsize(os.path.join(folder, name))
                except OSError:
                    pass
            out.append("%s%s: %d files, %.1f MB in all" % (os.path.relpath(folder, root), os.sep, len(shown), size / 1e6))
            continue
        for name in shown:
            if len(out) >= most:
                return out + ["... and more"]
            if name.endswith((".py", ".pyc", ".html", ".exe")) and folder == root:
                continue                                # The program folder if the data uses the same folder.
            try:
                info = os.stat(os.path.join(folder, name))
                out.append("%s: %d bytes, changed %s" % (os.path.relpath(os.path.join(folder, name), root), info.st_size, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(info.st_mtime))))
            except OSError:
                pass
    return out or ["(nothing yet)"]


# Effect categories
# All scenes use the same categories.

RETIRED_CATEGORIES = ("Any time",)      # Earlier category. All and other categories include its effects.


def tidy_categories(value):
    """Validate the categories and effect assignments.
    Return {"categories": [names], "effects": {effect name: [names]}}, or None.
    """
    try:
        names = []
        for n in value["categories"]:
            n = str(n).strip()[:24]
            if n and n.lower() not in [x.lower() for x in names]:
                names.append(n)
        effects = {}
        for effect, cats in value.get("effects", {}).items():
            kept = [c for c in names if c in cats]
            if kept and isinstance(effect, str) and len(effect) <= 60:
                effects[effect] = kept
        return {"categories": names[:30], "effects": effects}
    except (KeyError, TypeError, AttributeError):
        return None


def categories():
    """Load the saved categories. Use suggested categories for a new installation.
    Offer presets from later releases one time. Keep a preset deleted if the user removes it later.
    """
    raw, suggested = read_json(CATEGORIES), read_json(CATEGORY_DEFAULTS)
    saved = tidy_categories(raw)
    if saved is None:
        return tidy_categories(suggested) or {"categories": [], "effects": {}}
    later = offered(suggested)
    seen = offered(raw, "seeded")
    fresh = [name for name in later if name not in seen]
    later_cats, seen_cats = offered(suggested, "later_categories"), offered(raw, "seeded_categories")
    fresh_cats = [c for c in later_cats if c not in seen_cats]
    # Remove a discontinued default category one time. Keep its effects under All.
    # Keep a category that the user makes with the same name after migration.
    gone = offered(raw, "retired")
    leaving = [c for c in RETIRED_CATEGORIES if c not in gone and c in saved["categories"]]
    if leaving:
        saved = tidy_categories({"categories": [c for c in saved["categories"] if c not in leaving], "effects": saved["effects"]})
    if fresh or fresh_cats or leaving or any(c not in gone for c in RETIRED_CATEGORIES):
        for c in fresh_cats:
            if c.lower() not in [x.lower() for x in saved["categories"]] and len(saved["categories"]) < 30:
                saved["categories"].append(c)
        for name in fresh:
            wanted = suggested.get("effects", {}).get(name)
            if name not in saved["effects"] and isinstance(wanted, list):
                kept = [c for c in saved["categories"] if c in wanted]
                if kept:
                    saved["effects"][name] = kept
        with LOCK:
            write_json(CATEGORIES, dict(saved, seeded=sorted(set(seen) | set(later)), retired=sorted(set(gone) | set(RETIRED_CATEGORIES)),
                                        seeded_categories=sorted(set(seen_cats) | set(later_cats))))
    return saved


def offered(value, key="later"):
    """Return preset names from the "later" list of the defaults or the "seeded" list of the saved file.
    """
    names = value.get(key) if isinstance(value, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def write_changes(changes):
    """Callers hold the settings locks until all related files are installed or restored."""
    written = []
    try:
        for path, old, new in changes:
            write_json(path, new)
            written.append((path, old))
    except OSError:
        for path, old in reversed(written):
            try:
                write_json(path, old)
            except OSError:
                log("A settings rollback failed for " + os.path.basename(path))
        raise


def category_page(value):
    revision = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return dict(value, revision=revision)


def save_categories(wanted, rename=None, revision=None):
    """Save the categories from the page. Keep the record of presets from later releases."""
    with LOCK:
        current = categories()
        if revision is not None and revision != category_page(current)["revision"]:
            return "The categories changed. Check the latest list and try again."
        changes, updated = [], None
        if rename is not None:
            if not isinstance(rename, dict) or not KEPT["ready"]:
                return "Reload the categories and try again."
            old, new = rename.get("from"), rename.get("to")
            if (old not in current["categories"] or new in current["categories"]
                    or [new if c == old else c for c in current["categories"]] != wanted["categories"]):
                return "The categories changed. Reload and try again."
            kept = playlists()
            updated = [dict(p, category=new) if p["category"] == old else p for p in kept]
            if updated != kept:
                changes.append((PLAYLISTS, {"playlists": kept}, {"playlists": updated}))
        seen = set(offered(read_json(CATEGORIES), "seeded")) | set(offered(read_json(CATEGORY_DEFAULTS)))
        gone = set(offered(read_json(CATEGORIES), "retired")) | set(RETIRED_CATEGORIES)
        cats = set(offered(read_json(CATEGORIES), "seeded_categories")) | set(offered(read_json(CATEGORY_DEFAULTS), "later_categories"))
        changes.append((CATEGORIES, current, dict(wanted, seeded=sorted(seen), retired=sorted(gone), seeded_categories=sorted(cats))))
        write_changes(changes)
        if updated is not None:
            KEPT["lists"] = updated
    following = {p["id"] for p in playlists() if p["category"]}
    if following:
        replay(lambda playing: playing in following)


# Named playlists
# All scenes and sync groups can use the same playlists.
# A playlist stores effect names and IDs in order, or uses the current effects in a category.
# A scene uses the playlist ID to read the current entries.

PLAYLISTS = os.path.join(MAIN_DATA, "playlists.json")
LIST_ID = re.compile(r"^[a-z0-9]{6,16}$")
KEPT = {"lists": None, "ready": False}      # Playlist cache. ready means that all scenes are loaded.


def design_id(name):
    return SCENES[0]["engine"].design_id(name)


def tidy_playlist(value, legacy=None):
    """Return a valid playlist record, or None if the data is invalid."""
    try:
        name, which, seconds, category = str(value["name"]).strip()[:40], str(value["id"]), value.get("seconds", 300), value.get("category")
        effects, ids = value.get("effects", []), value.get("ids", [])
    except (KeyError, TypeError, AttributeError):
        return None
    if not name or not LIST_ID.match(which) or not isinstance(effects, list) or not isinstance(ids, list):
        return None
    # A phone copy has an independent ID. Keep the ID with its name through reordering and restarts.
    pairs = {}
    for i, label in enumerate(effects):
        if not isinstance(label, str) or not label.strip():
            continue
        label = label.strip()[:60]
        uid = ids[i] if i < len(ids) else (legacy or {}).get(label)
        if uid is not None and (not isinstance(uid, str) or not SCENES[0]["engine"].DESIGN_ID.fullmatch(uid)):
            return None
        pairs.setdefault(uid.upper() if uid else design_id(label), label)
        if len(pairs) >= 200:
            break
    return {"id": which, "name": name,
            "seconds": seconds if isinstance(seconds, int) and not isinstance(seconds, bool) and 10 <= seconds <= 86400 else 300,
            "category": category.strip()[:24] if isinstance(category, str) and category.strip() else None,
            "effects": list(pairs.values()), "ids": list(pairs)}


def first_playlists():
    """Migrate unnamed scene playlists to named playlists.
    Use one named playlist for scenes with the same list.
    Update the scenes and timers to use the new ID.
    """
    made = []
    for scene in SCENES:
        engine = scene["engine"]
        memory = engine.recall()
        old = memory.get("playlist") if isinstance(memory.get("playlist"), dict) else {}
        names = {m["id"]: m.get("name") for m in engine.library_designs(include_stale=True)}
        ids = [i for i in old.get("ids", []) if isinstance(i, str) and isinstance(names.get(i), str)]
        effects = [names[i] for i in ids]
        if not effects:
            continue
        same = next((p for p in made if p["ids"] == ids), None)
        if same is None:
            same = tidy_playlist({"id": secrets.token_hex(4), "name": "My playlist" if not made else (scene["name"] + " playlist")[:40],
                                  "seconds": old.get("seconds", 300), "effects": effects, "ids": ids})
            made.append(same)
        timers = [dict(e, what="list:" + same["id"]) if isinstance(e, dict) and e.get("what") == "playlist" else e
                  for e in memory.get("schedule", []) if isinstance(memory.get("schedule"), list)]
        engine.remember(playlist=dict(old, list=same["id"]), schedule=timers)
    if made:
        log("Playlists: %d made from the playlists the scenes had (%s)" % (len(made), ", ".join(p["name"] for p in made)))
    return made


def playlists():
    with LOCK:
        if KEPT["lists"] is None:
            if not KEPT["ready"]:
                return []                               # A request can arrive before scene loading completes.
            raw = installed_data(PLAYLISTS)
            if raw is not None:
                rows = raw.get("playlists")
                if not isinstance(rows, list) or len(rows) > 50:
                    raise RecoveryError(PLAYLISTS)
                legacy = {}
                if any(isinstance(row, dict) and "ids" not in row and row.get("effects") for row in rows):
                    # Recover older, name-only phone copies only when all scenes agree on one ID.
                    for scene in SCENES:
                        # Multi-controller recordings have not been bound to their
                        # devices yet. Use validated names and IDs only, never their frames.
                        for item in scene["engine"].library_designs(include_stale=True):
                            name, uid = item.get("name"), item.get("id")
                            if isinstance(name, str) and isinstance(uid, str) and scene["engine"].DESIGN_ID.fullmatch(uid):
                                if legacy.setdefault(name, uid) != uid:
                                    legacy[name] = None
                parsed = [tidy_playlist(v, legacy) for v in rows]
                if None in parsed:
                    raise RecoveryError(PLAYLISTS)
                KEPT["lists"] = parsed
            else:
                initial = first_playlists()
                write_json(PLAYLISTS, {"playlists": initial})
                KEPT["lists"] = initial
        return KEPT["lists"]


def playlist_effects(p):
    """Return the effect names in playlist order."""
    if p["category"]:
        kept = categories()["effects"]
        return sorted((n for n in kept if p["category"] in kept[n]), key=lambda n: n.lower())[:200]
    return p["effects"]


def playlist_ids(p, names):
    return [design_id(n) for n in names] if p["category"] else list(p["ids"])


def playlist_named(which):
    """Return {"ids", "seconds"} for the named playlist, or None if the ID does not exist."""
    p = next((p for p in playlists() if p["id"] == which), None)
    return {"ids": playlist_ids(p, playlist_effects(p)), "seconds": p["seconds"]} if p else None


def playlist_revision(playlist):
    return hashlib.sha256(json.dumps(playlist, sort_keys=True).encode()).hexdigest()[:20]


def playlists_shown():
    """Return playlists for the page, with current effect names and IDs."""
    out = []
    for p in playlists():
        names = playlist_effects(p)
        out.append({"id": p["id"], "name": p["name"], "seconds": p["seconds"], "category": p["category"],
                    "effects": names, "ids": playlist_ids(p, names), "revision": playlist_revision(p)})
    return out


def play_targets():
    """List sync groups with lights, then individual scenes without a sync group.
    The "keep" field identifies the scene that stores the timer.
    A timer on one group member controls the full group.
    """
    out = []
    for group in sorted({group_of(s) for s in SCENES if group_of(s)}):
        members = [s for s in SCENES if group_of(s) == group and s["engine"].CONTROLLERS]
        if members:
            out.append({"key": "g%d" % group, "group": group, "name": "Sync group %d" % group, "keep": members[0]["id"],
                        "scenes": [s["name"] for s in members], "playing": members[0]["engine"].now_playing()})
    for s in SCENES:
        if s["engine"].CONTROLLERS and not group_of(s):
            out.append({"key": "s" + s["id"], "scene": s["id"], "name": s["name"], "keep": s["id"], "scenes": [s["name"]], "playing": s["engine"].now_playing()})
    return out


def playlists_page():
    shown = playlists_shown()
    for playlist in shown:
        playlist["copies"] = [uid != design_id(n) for uid, n in zip(playlist["ids"], playlist["effects"])]
    return {"playlists": shown, "targets": play_targets(), "categories": categories()["categories"]}


def schedule_mark(scene, entries):
    return hashlib.sha256(json.dumps([group_of(scene), entries], sort_keys=True).encode()).hexdigest()[:20]


def schedule_page():
    """List all timers for the Schedule page. Include the scene that stores each timer."""
    timers, revisions = [], {}
    for s in SCENES:
        engine = s["engine"]
        if not engine.CONTROLLERS:
            continue
        entries = engine.saved_schedule()
        revisions[s["id"]] = schedule_mark(s, entries)
        for e in entries:
            named = e["what"] and e["what"] != "playlist" and not e["what"].startswith("list:")
            timers.append(dict(e, scene=s["id"], target=("g%d" % group_of(s)) if group_of(s) else "s" + s["id"],
                               effect=engine.design_name(e["what"]) if named else ""))
    return {"timers": timers, "revisions": revisions, "targets": play_targets(), "playlists": [{"id": p["id"], "name": p["name"]} for p in playlists()],
            "clock": time.strftime("%H:%M"), "day": time.localtime().tm_wday}


def save_schedule(body):
    """Check both scenes before you move a timer. Hold the same settings locks that the Remote uses."""
    changes = body.get("changes", [body])          # Earlier pages supplied a scene directly.
    if not isinstance(changes, list) or not 1 <= len(changes) <= 2:
        return "Bad request."
    with LOCK, ExitStack() as locks:
        updates, seen = [], set()
        for change in changes:
            if not isinstance(change, dict):
                return "Bad request."
            scene = scene_named(change.get("scene"))
            if not scene or not scene["engine"].CONTROLLERS:
                return "That scene is not there any more."
            entries, engine = change.get("entries"), scene["engine"]
            if scene["id"] in seen or not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                return "Bad request."
            seen.add(scene["id"])
            if len(entries) > 20:
                return "One scene holds up to 20 events."
            locks.enter_context(engine.MEMORY_LOCK)
            old = read_json(engine.MEMORY)
            if not isinstance(old, dict):
                if os.path.exists(engine.MEMORY):
                    return "This scene's settings could not be read."
                old = {}
            if not isinstance(old.get("schedule", []), list):
                return "This scene's events could not be read."
            previous = engine.saved_schedule(old.get("schedule", []))
            if "changes" in body and change.get("revision") != schedule_mark(scene, previous):
                return "The schedule changed. Check the events and try again."
            wanted = []
            for entry in entries:
                entry = dict(entry)
                # Existing events already know their ID, including copies made on the phone.
                if not entry.get("what") and isinstance(entry.get("effect"), str) and entry["effect"].strip():
                    entry["what"] = design_id(entry["effect"])
                wanted.append(entry)
            saved = engine.saved_schedule(wanted)
            if len(saved) != len(wanted):
                return "Check the event times."
            updates.append((len(saved) - len(previous), engine, old, saved, previous))

        # Write the destination first, so even a power loss between file replacements cannot lose a timer.
        updates.sort(key=lambda step: step[0], reverse=True)
        if len(updates) == 2:
            if [step[0] for step in updates] != [1, -1]:
                return "Bad request."
            _, destination, _, after, before = updates[0]
            _, _, _, left, original = updates[1]
            added, removed = list(after), list(original)
            try:
                for event in before:
                    added.remove(event)
                for event in left:
                    removed.remove(event)
            except ValueError:
                return "The schedule changed. Check the events and try again."
            if added != removed:
                return "The schedule changed. Check the events and try again."
            uid = added[0]["what"]
            if destination.DESIGN_ID.fullmatch(uid) and not any(d["id"] == uid for d in destination.library_designs()):
                return "That effect is not on the destination lights yet."
        written = []
        try:
            for _, engine, old, saved, _ in updates:
                write_json(engine.MEMORY, dict(old, schedule=saved))
                written.append((engine, old))
        except OSError:
            for engine, old in written:
                try:
                    write_json(engine.MEMORY, old)
                except OSError:
                    return "The event may be on both scenes. Check the schedule."
            return "The schedule could not be saved. Check the data folder and try again."
    return None


def replay(match, scenes=None):
    """Apply a playlist change to scenes that play it. Keep the active effect in playback."""
    for scene in SCENES if scenes is None else scenes:
        engine = scene["engine"]
        which = engine.now_playing()["list"] if engine.CONTROLLERS else None
        if which and match(which):
            with SYNC_ORDER:
                current = reserve_action(scene, "refresh")
            threading.Thread(target=engine.refresh_playlist, args=(which, current), daemon=True).start()


PLAYLIST_CHANGED = "This playlist changed elsewhere. Check the latest version and try again."


def change_playlists(body, receipt=None):
    """Save a playlist with {"save": {...}}. Create an ID if the record has no ID.
    Delete a playlist with {"remove": id}. Return the error and saved playlist ID.
    """
    with LOCK, ExitStack() as locks:
        changes = []
        if not KEPT["ready"]:
            return "LED Studio is still starting. Try again in a moment.", None
        kept = list(playlists())
        sent = body.get("save") if isinstance(body.get("save"), dict) else {}
        existing = body["remove"] if isinstance(body.get("remove"), str) else sent.get("id")
        previous = next((p for p in kept if p["id"] == existing), None)
        if existing and (receipt is not None or "revision" in body):
            if not previous or body.get("revision") != playlist_revision(previous):
                return PLAYLIST_CHANGED, None
        if isinstance(body.get("remove"), str):
            gone = body["remove"]
            if not any(p["id"] == gone for p in kept):
                return "That playlist is not there any more.", None
            kept = [p for p in kept if p["id"] != gone]
            for scene in SCENES:                        # Keep playback of the current effects on scenes that use the removed playlist.
                engine = scene["engine"]
                locks.enter_context(engine.MEMORY_LOCK)
                memory = engine.recall()
                old = memory.get("playlist")
                if isinstance(old, dict) and old.get("list") == gone:
                    changes.append((engine.MEMORY, memory, dict(memory, playlist=dict(old, list=None))))
            which = None
        else:
            fresh = not sent.get("id")
            legacy = dict(zip(previous["effects"], previous["ids"])) if previous and "ids" not in sent else None
            wanted = tidy_playlist(dict(sent, id=secrets.token_hex(4) if fresh else sent.get("id")), legacy)
            if wanted is None:
                return "A playlist needs a name.", None
            if not fresh and not any(p["id"] == wanted["id"] for p in kept):
                return "That playlist is not there any more.", None
            if any(p["id"] != wanted["id"] and p["name"].lower() == wanted["name"].lower() for p in kept):
                return 'There is already a playlist called "%s".' % wanted["name"], None
            if wanted["category"] and wanted["category"] not in categories()["categories"]:
                return "That category is not there any more.", None
            if wanted["category"]:
                wanted["effects"] = []                  # Read the current effects from the category.
                wanted["ids"] = []
            if fresh and len(kept) >= 50:
                return "There is room for 50 playlists. Delete one first.", None
            kept = [wanted if p["id"] == wanted["id"] else p for p in kept] if not fresh else kept + [wanted]
            which = wanted["id"]
        changes.append((PLAYLISTS, {"playlists": KEPT["lists"]}, {"playlists": kept}))
        write_changes(changes)
        KEPT["lists"] = kept
        # A second page could edit this playlist while replay is running. The next queued
        # edit must be based on our own successful write, never on that other page's version.
        if receipt is not None and which:
            receipt["committed"] = playlist_revision(wanted)
    if which:
        replay(lambda playing: playing == which)
    return None, which


def play_on(body):
    """Start playback on a scene and its sync peers, or on a sync group.
    Use "list" for a playlist, "effect" for an effect name, or "power" for on or off.
    Return an error or None if the operation succeeds.
    """
    group, on = body.get("group"), body.get("on", True)
    if isinstance(body.get("list"), str) and isinstance(on, bool):
        act = ("/api/playlist", {"list": body["list"], "on": on})
    elif isinstance(body.get("effect"), str) and body["effect"].strip():
        act = ("/api/play", {"id": design_id(body["effect"]), "library": True})
    elif isinstance(body.get("power"), bool):
        act = ("/api/power", {"on": body["power"]})
    else:
        return "Bad request."
    with SYNC_ORDER:
        source = None
        if isinstance(group, int) and not isinstance(group, bool) and 1 <= group <= 9:
            targets = [s for s in SCENES if group_of(s) == group and s["engine"].CONTROLLERS]
        else:
            source = scene_named(body.get("scene")) if isinstance(body.get("scene"), str) else None
            targets = ([source] + partners(source)) if source and source["engine"].CONTROLLERS else []
        stop = act[0] == "/api/power" and act[1]["on"] is False
        commands = [(s, reserve_action(s, act[0], source if s is not source else None, observe=act[0] == "/api/playlist", stop=stop))
                    for s in targets]
    if not targets:
        return "There are no lights there to play on."
    if act[0] == "/api/playlist":
        # A deleted list must not cancel a pending stop. Equally, a slow lookup
        # must not start this list after a later stop has already taken effect.
        if playlist_named(act[1]["list"]) is None:
            return "That playlist is not there any more."
        with SYNC_ORDER:
            if not all(check() for _, check in commands):
                return None
            commands = [(s, reserve_action(s, act[0], source if s is not source else None)) for s in targets]
    problems = []

    def run(scene, current):
        try:
            if not current():
                return
            # Start an effect only where it has frames for the lights.
            # A missing recording would stop existing playback and show no effect.
            if act[0] == "/api/play" and not scene["engine"].design_name(act[1]["id"]):
                problems.append("%s: that effect is not on these lights yet" % scene["name"])
                return
            found = scene["engine"].apply_action(*act, current=current)
            if found:
                problems.extend('%s: %s' % (scene["name"], p) for p in found)
        except Exception as e:
            problems.append("%s: %s" % (scene["name"], e))
            log("Playing on %s failed:\n%s" % (scene["name"], traceback.format_exc()))
    log("Play on %s: %s %s" % (", ".join(s["name"] for s in targets), act[0], logbook.safe(act[1])), True)
    threads = [threading.Thread(target=run, args=command, daemon=True) for command in commands]
    for t in threads:
        t.start()
    for t in threads:
        t.join(6)                                       # Continue without a reply from an offline light.
    return "; ".join(dict.fromkeys(problems))[:400] or None


# Optional Remote PIN
# Set four digits on the Mobile view page in Studio.
# The PIN controls access to the Remote and can also control access to Studio.
# The server remembers an accepted device for one month.

PIN_COOKIE = "led_session"
SESSION_SECONDS = 30 * 86400
ATTEMPTS = {}               # Per-address count of incorrect attempts and next permitted time.
ATTEMPT_LOCK = threading.Lock()
PAGES = ("/", "/index.html", "/studio", "/studio/", "/studio/index.html")


def settings(*, clearing_pins=False):
    stored = installed_data(SETTINGS)
    if stored is None:
        # Migrate the PIN from the first scene's settings one time.
        old = installed_data(os.path.join(MAIN_DATA, "remote-state.json")) or {}
        stored = {"pin": old.get("pin"), "sessions": old.get("sessions") or {}}
    # A malformed record is not consent to disable protection. An explicit
    # --clear-pin may still clear bad PIN fields in an otherwise readable file.
    if not clearing_pins:
        for key in ("pin", "protect"):
            record = stored.get(key)
            if record is not None and (not isinstance(record, dict)
                                       or any(not isinstance(record.get(k), str) or not record[k] for k in ("salt", "hash"))
                                       or ("studio" in record and type(record["studio"]) is not bool)):
                raise RecoveryError(SETTINGS)
    return stored


def keep_settings(**changes):
    with LOCK:
        stored = settings()
        stored.update(changes)
        write_json(SETTINGS, stored)
    log("Server settings changed: %s" % ", ".join(sorted(changes)), True)        # Record the PIN type only.


def pin_record():
    p = settings().get("pin")
    return p if isinstance(p, dict) and p.get("hash") and p.get("salt") else None


def pin_hash(pin, salt):
    return hashlib.sha256((salt + pin).encode("utf-8")).hexdigest()


def pin_guards(path):
    """Return True if this address requires the Remote PIN."""
    p = pin_record()
    if not p or path == "/api/unlock":
        return False
    if path == "/studio" or path.startswith("/studio/"):
        return bool(p.get("studio"))
    return True


def session_ok(token):
    expires = (settings().get("sessions") or {}).get(token) if token else None
    return isinstance(expires, (int, float)) and expires > time.time()


def new_session(only=False, **changes):
    """Add a session for a device that supplied the PIN. With only=True, remove the other sessions."""
    token = secrets.token_urlsafe(24)
    with LOCK:
        now = time.time()
        kept = {} if only else {t: e for t, e in (settings().get("sessions") or {}).items() if isinstance(e, (int, float)) and e > now}
        kept = dict(sorted(kept.items(), key=lambda item: item[1])[-99:])
        kept[token] = now + SESSION_SECONDS
        keep_settings(sessions=kept, **changes)
    return token


def try_pin(address, pin, record=None, which="pin"):
    """Check the Remote PIN, or the Preset Protection PIN if record supplies it.
    Increase the wait time after each incorrect attempt from the same address.
    """
    with ATTEMPT_LOCK:
        key = (which, address)
        tries, wait_until = ATTEMPTS.get(key, [0, 0])
        if time.time() < wait_until:
            return "Too many wrong tries. Wait %d seconds and try again." % (int(wait_until - time.time()) + 1)
        p = record or pin_record()
        if p and isinstance(pin, str) and hmac.compare_digest(pin_hash(pin, p["salt"]), p["hash"]):
            ATTEMPTS.pop(key, None)
            return None
        tries += 1
        pause = 0 if tries < 5 else min(600, 30 * 2 ** (tries - 5))
        ATTEMPTS[key] = [tries, time.time() + pause]
        return "That PIN is not right." + (" Wait %d seconds before trying again." % pause if pause else "")


# Preset Protection uses a second PIN for delete operations.
# Set it on the Preset Protection page. The server checks it before deletion of effects, categories, or scenes.

def protect_record():
    p = settings().get("protect")
    return p if isinstance(p, dict) and p.get("hash") and p.get("salt") else None


def may_delete(handler):
    """Check the X-Protect-Pin header for permission to delete.
    Return None if the request has permission, or return an error.
    """
    p = protect_record()
    if not p:
        return None
    pin = handler.headers.get("X-Protect-Pin")
    if not pin:
        return "Preset Protection is on: the PIN is needed to delete this."
    return try_pin(handler.client_address[0], pin, p, "protect")


def set_protect(handler, body):
    """Set, change, or remove the Preset Protection PIN.
    The current PIN is necessary for a change or removal.
    """
    p = protect_record()
    if p:
        problem = try_pin(handler.client_address[0], body.get("current"), p, "protect")
        if problem:
            return "The current PIN is needed to change this. " + problem
    pin = body.get("pin")
    if pin in ("", None):
        keep_settings(protect=None)
    elif isinstance(pin, str) and re.match(r"^\d{4}$", pin):
        salt = secrets.token_hex(8)
        keep_settings(protect={"salt": salt, "hash": pin_hash(pin, salt)})
    else:
        return "The PIN must be four digits."
    return None


def pin_settings():
    p = pin_record()
    return {"pin": bool(p), "pinStudio": bool(p and p.get("studio"))}


def set_pin(body):
    """Set, change, or remove the Remote PIN.
    Return the error and the session token for the browser if the call sets a PIN.
    """
    token = None
    if "pin" in body:
        pin = body["pin"]
        if pin in ("", None):
            keep_settings(pin=None, sessions={})
        elif isinstance(pin, str) and re.match(r"^\d{4}$", pin):
            salt = secrets.token_hex(8)
            record = {"salt": salt, "hash": pin_hash(pin, salt), "studio": bool(body.get("pinStudio", (pin_record() or {}).get("studio")))}
            # Replace the PIN and invalidate previous sessions in a single disk write.
            token = new_session(only=True, pin=record)
        else:
            return "The PIN must be four digits.", None
    elif isinstance(body.get("pinStudio"), bool) and pin_record():
        p = dict(pin_record())
        p["studio"] = body["pinStudio"]
        keep_settings(pin=p)
    return None, token


# HTTP port configuration
# Both pages use one port by default. Use 8080 unless config.json supplies a different value.
# Advanced can set a separate Studio port. That port serves both pages. The Remote port serves the Remote.
# Open the new ports while the old ones stay open. Close the old ports after confirmation from the page.
# If the page does not confirm access, close the new ports.

DEFAULT_PORT = 8080
PORTS = {"remote": DEFAULT_PORT, "studio": DEFAULT_PORT}
LISTENERS = {}              # Port number to server instance.
PENDING = {}                # Unconfirmed change: {"remote", "studio", "opened": [ports], "timer"}.
FIXED_PORT = option("port", None)       # A startup port overrides the Advanced page.


class Listener(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse can allow two instances on one port.
    # Use exclusive access so only one instance controls the lights.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def shutdown_request(self, request):
        """Wait for the client to close the connection, for a maximum of 15 seconds.
        Apple container port forwarding can discard unsent response data if the server closes first.
        A browser normally closes the connection after it receives the full response.
        """
        give_up = time.monotonic() + 15
        try:
            while time.monotonic() < give_up:
                request.settimeout(max(0.01, give_up - time.monotonic()))
                if not request.recv(65536):
                    break
        except OSError:
            pass
        super().shutdown_request(request)


def valid_port(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1024 <= value <= 65535


# Secure Remote
# Phone browsers require HTTPS for camera access. secure.py supplies a self-signed certificate.
# Use port 8443 or the next available port through 8452. /api/secure reports the port.
# Keep the HTTPS port independent of the Remote port so certificate exceptions and network rules remain valid.
# --secure-port selects one port. A value of 0 disables HTTPS. Studio uses HTTP.

SECURE = {"port": 0, "why": "", "addresses": []}
SECURE_PORT = 8443


# Host name validation
# DNS rebinding can let a browser use the origin of an external site to reach a local server.
# Check the Host header before processing a request. Accept numeric addresses, names with no dot,
# local suffixes from HOME_ENDINGS, and names added by the owner.
# Read additional names from --hosts, LED_STUDIO_HOSTS, or "hosts" in server-settings.json.

HOME_ENDINGS = (".local", ".lan", ".home", ".home.arpa", ".internal", ".intranet", ".localdomain", ".localhost", ".fritz.box")
MORE_HOSTS = {h.strip().lower().strip(".") for h in (option("hosts", "") or "").split(",") if h.strip()}


def host_allowed(header):
    """Check whether the request's Host header names an address that this server permits."""
    host = (header or "").strip().lower()
    if not host:
        return True                                     # Request has no Host header.
    if host.startswith("["):                            # An IPv6 address can use brackets and an optional port.
        name = host[1:host.find("]")] if "]" in host else host
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    name = name.strip(".")
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    if not re.fullmatch(r"[a-z0-9_.-]{1,253}", name):
        return False
    if "." not in name or name.endswith(HOME_ENDINGS):
        return True
    more = MORE_HOSTS | {h.strip().lower().strip(".") for h in more_hosts()}
    # A name with no dot can match only as a full name.
    # For example, "com" does not allow names that end in ".com".
    return any(name == h or ("." in h and name.endswith("." + h)) for h in more if h)


def is_led_studio(port):
    """Check that the service at this local port is LED Studio."""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/api/secure")
            said = conn.getresponse().getheader("Server") or ""
        finally:
            conn.close()
        return said.startswith(("LEDStudio/", "Remote/"))
    except (OSError, http.client.HTTPException):
        return False


class SecureListener(Listener):
    context = None

    def get_request(self):
        sock, address = self.socket.accept()
        sock.settimeout(30)                              # The request thread does the TLS handshake.
        return self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address

    def handle_error(self, request, client_address):
        # A browser can close a handshake for an untrusted certificate.
        # A plain HTTP connection to this port can also fail. Omit both events from the log.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def open_secure(remote):
    """Open the HTTPS port. If this fails, write the error to SECURE["why"] and continue without HTTPS.
    """
    wanted = option("secure-port", os.environ.get("LED_STUDIO_SECURE_PORT"))
    if wanted is None:
        tries = [p for p in range(SECURE_PORT, SECURE_PORT + 10) if p not in LISTENERS and p not in (remote, PORTS["studio"])]
    else:
        try:
            port = int(wanted)
        except ValueError:
            port = -1
        if port == 0:
            SECURE["why"] = "switched off (--secure-port 0)"
            return
        if not valid_port(port) or port in LISTENERS:
            SECURE["why"] = "port %s cannot be used for it" % wanted
            return
        tries = [port]
    try:
        import secure
        import ssl
        context, named, fresh = secure.context(os.path.join(MAIN_DATA, "secure"))
    except Exception as e:                               # SSL is unavailable, or the data folder is not writable.
        SECURE["why"] = "%s: %s" % (e.__class__.__name__, e)
        log("The secure port could not be opened: %s" % SECURE["why"])
        return
    server = None
    for port in tries:
        try:
            server = SecureListener(("0.0.0.0", port), Front)
            break
        except OSError as e:                             # Try the next port if another program uses this one.
            SECURE["why"] = "port %d cannot be used (%s)" % (port, e.strerror or e.__class__.__name__)
    if server is None:
        if len(tries) > 1:
            SECURE["why"] = "ports %d to %d are all in use" % (tries[0], tries[-1])
        log("The secure port could not be opened: %s" % SECURE["why"])
        return
    server.context = context
    SECURE["why"] = ""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    SECURE.update(port=port, addresses=named, server=server)
    log("The mobile view is also on the secure port %d%s" % (port, " (a certificate was made for it: %s)" % ", ".join(named) if fresh else ""))


def saved_ports(config=None, stored=None):
    """Select ports from startup options, Advanced page settings, or config.json, in that order."""
    if FIXED_PORT is not None:
        return int(FIXED_PORT), int(FIXED_PORT)
    base = (read_dict(MAIN_CONFIG) if config is None else config).get("port", DEFAULT_PORT)
    base = base if valid_port(base) else DEFAULT_PORT
    chosen = (settings() if stored is None else stored).get("ports")
    chosen = chosen if isinstance(chosen, dict) else {}
    remote = chosen["remote"] if valid_port(chosen.get("remote")) else base
    studio = chosen["studio"] if valid_port(chosen.get("studio")) else remote
    return remote, studio


def listen(ports):
    """Open the requested ports that are not open.
    Return the opened ports and None. On failure, close the new ports and return an empty list and the error.
    """
    fresh = {}
    for port in sorted(set(ports) - set(LISTENERS)):
        try:
            fresh[port] = Listener(("0.0.0.0", port), Front)
        except OSError as e:
            for server in fresh.values():
                server.server_close()
            return [], "Port %d cannot be used on this machine (%s). Nothing was changed." % (port, e.strerror or e.__class__.__name__)
    for port, server in fresh.items():
        LISTENERS[port] = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return list(fresh), None


def stop_listening(ports):
    """Close the ports after a short delay so a response already in progress can complete."""
    def close(server):
        time.sleep(1.5)
        server.shutdown()
        server.server_close()
    for port in ports:
        server = LISTENERS.pop(port, None)
        if server:
            threading.Thread(target=close, args=(server,), daemon=True).start()


def drop_pending(token=None):
    """Cancel an unconfirmed port change. Close the ports that it opened."""
    with LOCK:
        if PENDING and (token is None or PENDING.get("token") is token):      # Cancel only the port change that timed out.
            PENDING["timer"].cancel()
            stop_listening([p for p in PENDING["opened"] if p not in PORTS.values()])
            PENDING.clear()


def home_address():
    """Return the address that phones use to reach the server on the local network.
    Return None if there is no network connection or if the server runs in a container.
    """
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.0.2.1", 9))              # Get the local address without sending a packet.
            found = probe.getsockname()[0]
        finally:
            probe.close()
        return found if ipaddress.ip_address(found).is_private and not found.startswith("127.") else None
    except (OSError, ValueError):
        return None


def more_hosts():
    """Return the additional host names from the Advanced page."""
    return [h for h in (settings().get("hosts") or []) if isinstance(h, str)]


def set_hosts(given):
    """Save additional host names from the Advanced page.
    Accept a list or a line with names separated by commas or spaces.
    Return an error for invalid names, or None if the save completes.
    """
    names = given if isinstance(given, list) else re.split(r"[\s,;]+", given) if isinstance(given, str) else None
    if names is None:
        return "Bad request."
    clean = []
    for n in names:
        n = str(n).strip().lower().strip(".")
        n = re.sub(r"^[a-z]+://", "", n).split("/")[0].rsplit(":", 1)[0].strip(".") if n else n      # For a full URL, use its host name.
        if not n:
            continue
        if not re.fullmatch(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*", n) or len(n) > 253:
            return "\"%s\" is not a name a computer is opened by (for example leds.example.com)." % one_line(n, 60)
        if n not in clean:
            clean.append(n)
    if len(clean) > 12:
        return "Twelve names at most."
    keep_settings(hosts=clean)
    return None


def port_settings():
    return {"remote": PORTS["remote"], "studio": PORTS["studio"], "fixed": FIXED_PORT is not None, "default": DEFAULT_PORT,
            "secure": SECURE["port"], "address": home_address(), "hosts": more_hosts(),
            "folder": HERE, "data": MAIN_DATA, "python": sys.version.split()[0]}


def change_ports(body):
    """Open the new ports from {remote, studio} while the old ports stay open.
    Use {confirm: true} to keep the new ports and close the old ports.
    Use {cancel: true} to close the new ports.
    Return the error or None, and the response data.
    """
    with LOCK:
        if body.get("confirm") or body.get("cancel"):
            if not PENDING:
                return "That change is no longer waiting. Nothing was changed.", None
            if body.get("cancel"):
                PENDING["timer"].cancel()
                stop_listening([p for p in PENDING["opened"] if p not in PORTS.values()])
                PENDING.clear()
                return None, port_settings()
            proposed = {k: PENDING[k] for k in ("remote", "studio")}
            try:
                keep_settings(ports=proposed)
            except OSError:
                drop_pending()
                return "The ports could not be saved. The old ports are still in use.", None
            PENDING["timer"].cancel()
            old = set(PORTS.values())
            PORTS.update(proposed)
            PENDING.clear()
            stop_listening(old - set(PORTS.values()))
            return None, port_settings()
        if FIXED_PORT is not None:
            return "The port was chosen when the server was started (--port), so it cannot be changed here.", None
        remote, studio = body.get("remote"), body.get("studio")
        if not valid_port(remote) or not valid_port(studio):
            return "A port is a whole number from 1024 to 65535.", None
        carried = []                                    # Keep ports from the earlier unconfirmed request if the new request needs them.
        if PENDING:
            PENDING["timer"].cancel()
            carried = [p for p in PENDING["opened"] if p in (remote, studio) and p in LISTENERS]
            stop_listening([p for p in PENDING["opened"] if p not in PORTS.values() and p not in carried])
            PENDING.clear()
        if (remote, studio) == (PORTS["remote"], PORTS["studio"]):
            stop_listening([p for p in carried if p not in PORTS.values()])
            return None, dict(port_settings(), same=True)
        opened, problem = listen([remote, studio])
        if problem:
            stop_listening([p for p in carried if p not in PORTS.values()])
            return problem, None
        token = object()
        timer = threading.Timer(45, drop_pending, [token])
        timer.daemon = True
        PENDING.update(remote=remote, studio=studio, opened=opened + carried, timer=timer, token=token)
        timer.start()
        return None, {"pending": True, "remote": remote, "studio": studio}


# HTTP request handlers

# Bulk transfers use a separate archive from the single-scene Remote backup.
BULK_PENDING = os.path.join(MAIN_DATA, "bulk-import.zip")
BULK_DRAFT = os.path.join(MAIN_DATA, "bulk-import-draft.zip")
BULK_STATUS = os.path.join(MAIN_DATA, "bulk-import-result.json")
BULK_LOCK = threading.Lock()
BULK_DRAFT_TOKEN = None
BULK_EXPORTS = {}
BULK_EXPORT_LOCK = threading.Lock()
BULK_RESTART = threading.Event()
BULK_ACTIONS = ("overwrite", "merge", "skip")
BULK_EFFECT = re.compile(r"[A-Za-z0-9 _\-()']{1,60}")
BULK_DESIGN = re.compile(r"[0-9A-Fa-f-]{8,40}")
BULK_MAPS = {"active": "Active map", "original": "Original map",
             "controller": "Controller map", "studio": "Studio map"}
BULK_SERVER_KEYS = ("ports", "hosts", "detail")
BULK_REMOTE_KEYS = ("level", "speed", "transition", "hidden", "favorites", "playlist", "library")
BULK_BUILDER_KEYS = ("objects", "bends", "out", "grid", "snap", "current")
BULK_DEVICE_KEYS = ("name", "ip", "leds", "kind", "channels", "sku", "frame", "bytes", "emptyVerify",
                    "gen1", "playbackFps", "rt_version", "spacing", "uid", "binding", "hardware", "excluded")
BULK_ERRORS = (ValueError, TypeError, KeyError, OverflowError, RecursionError, zipfile.BadZipFile,
               NotImplementedError, RuntimeError, EOFError, zlib.error)


def bulk_fields(value, keys):
    return {key: value[key] for key in keys if key in value}


def bulk_config(config):
    return dict(bulk_fields(config, ("port",)), controllers=[
        bulk_fields(device, BULK_DEVICE_KEYS) for device in config.get("controllers", [])])


def bulk_row(kind, name, value=None, **identity):
    return {"type": kind, "name": name, "data": value, **identity}


def bulk_map_path(layout, which):
    names = {"original": "layout-original.json", "controller": "map-controller.json", "studio": "map-studio.json"}
    return layout if which == "active" else os.path.join(os.path.dirname(os.path.abspath(layout)), "layout-backups", names[which])


def bulk_effect_files(home, uid):
    return {role: os.path.join(home, folder, uid + ext) for role, folder, ext in (
        ("frames", "library", ".bin"), ("script", "library", ".js"),
        ("settings", "library", ".settings"), ("preview", "previews", ".json"))}


def bulk_objects(types):
    if "setting" in types:
        stored = settings()
        yield bulk_row("setting", "Server settings", {key: stored.get(key) for key in BULK_SERVER_KEYS}, id="server"), {}
    if {"setting", "arrangement"} & types:
        room = installed_data(BUILDER) or {}
        if "setting" in types:
            yield bulk_row("setting", "Scene Builder settings",
                           bulk_fields(room, BULK_BUILDER_KEYS), id="builder"), {}
        if "arrangement" in types:
            for name, value in builder_kept(room).items():
                yield bulk_row("arrangement", name, value), {}
    if "category" in types:
        data = categories()
        for name in data["categories"]:
            yield bulk_row("category", name, [effect for effect, names in data["effects"].items() if name in names]), {}
    if "playlist" in types:
        for row in playlists():
            yield bulk_row("playlist", row["name"], row, id=row["id"]), {}
    if "effect" in types:
        engine = SCENES[0]["engine"]
        deleted = {name.casefold() for name in engine.deleted_effects()}
        for path in sorted(Path(engine.MY_EFFECTS).glob("*.js")):
            if BULK_EFFECT.fullmatch(path.stem) and path.stem.casefold() not in deleted:
                yield bulk_row("effect", path.stem, id=path.stem), {"source": path}


def bulk_scene_objects(scene, types):
    sid, name, engine = scene["id"], scene["name"], scene["engine"]
    if "scene" in types:
        config = bulk_config(installed_data(engine.CONFIG_PATH) or {})
        yield bulk_row("scene", name, {"config": config, "group": SYNC.get(sid)}, scene=sid), {}
    if "setting" in types:
        value = bulk_fields(installed_data(engine.MEMORY) or {}, BULK_REMOTE_KEYS)
        yield bulk_row("setting", name + " Remote settings", value, id="remote", scene=sid), {}
    if "schedule" in types:
        yield bulk_row("schedule", name + " schedule", engine.saved_schedule(), scene=sid), {}
    if "map" in types:
        for which, label in BULK_MAPS.items():
            value = installed_data(bulk_map_path(engine.LAYOUT, which))
            if value is not None:
                yield bulk_row("map", name + " · " + label, value, id=which, scene=sid), {}
    if "effect" not in types:
        return
    map_mark = engine.map_mark()
    legacy_marks = engine.legacy_map_marks(map_mark)
    for path in sorted(Path(engine.LIBRARY).glob("*.json")):
        if not BULK_DESIGN.fullmatch(path.stem):
            continue
        meta = installed_data(path)
        if meta is None or meta.get("id") != path.stem or not isinstance(meta.get("name"), str):
            raise RecoveryError(path)
        files = {role: file for role, file in bulk_effect_files(engine.DATA, path.stem).items() if os.path.isfile(file)}
        if meta.get("sourceOnly") is True or "frames" not in files:
            if "script" not in files:
                continue
            files.pop("frames", None)
            meta.update(sourceOnly=True, members=[])
        elif "members" not in meta:
            engine.bind_legacy(meta, legacy_marks, map_mark)
        yield bulk_row("effect", meta["name"], meta, id=path.stem, scene=sid), files


def bulk_scan(types, visit):
    with SETUP_LOCK, EFFECTS_LOCK:
        with LOCK:
            for row, files in bulk_objects(types):
                visit(row, files)
        for scene in SCENES:
            engine = scene["engine"]
            with engine.MAPS_LOCK, engine.DESIGN_LOCK, engine.ACTION, engine.SHAPE_LOCK, engine.MEMORY_LOCK:
                for row, files in bulk_scene_objects(scene, types):
                    visit(row, files)


def bulk_inventory(rows):
    titles = {row["scene"]: row["name"] for row in rows if row["type"] == "scene" and "scene" in row}
    items = []
    for index, row in enumerate(rows):
        item = dict(bulk_fields(row, ("type", "name", "scene")), key=bulk_transfer.object_key(row), index=index)
        if row["type"] == "effect":
            sid = row.get("scene")
            item["detail"] = titles.get(sid, sid) if sid else "My effects script"
        items.append(item)
    return items


def bulk_snapshot(output, filters, keys=None):
    types = set(filters[0] or bulk_transfer.TYPES)
    if keys is not None:
        types = {json.loads(key)[0] for key in keys}
    with tempfile.TemporaryDirectory(dir=MAIN_DATA) as folder:
        objects = []

        def keep(row, files):
            if not bulk_transfer.matches(row, filters) or keys is not None and bulk_transfer.object_key(row) not in keys:
                return
            staged = {}
            for role, source in files.items():
                dest = os.path.join(folder, "%d-%s" % (len(objects), role))
                if role == "frames":
                    try:                      # Published recordings are atomically replaced.
                        os.link(source, dest)
                        staged[role] = dest
                        continue
                    except OSError:
                        pass
                shutil.copyfile(source, dest)
                staged[role] = dest
            objects.append((row, staged))

        bulk_scan(types, keep)
        if keys is not None and len(objects) != len(keys):
            raise ValueError("Some selected objects changed. Reopen the dialog to refresh the list.")
        log("Bulk export staged %d objects and %d attachments. Compressing ZIP." %
            (len(objects), sum(len(files) for _, files in objects)))
        bulk_transfer.write_archive(output, objects)


def bulk_expire_export(token):
    with BULK_EXPORT_LOCK:
        job = BULK_EXPORTS.pop(token, {})
    if "output" in job:
        job["output"].close()


def bulk_prepare_export(token, job, keys):
    output = None
    try:
        output = tempfile.TemporaryFile(dir=MAIN_DATA)
        log("Bulk export scanning for %d selected objects." % len(keys))
        bulk_snapshot(output, ([], ""), keys)
        log("Bulk export prepared %d ZIP bytes." % output.tell())
    except Exception as err:
        if output is not None:
            output.close()
        output = None
        log("Bulk export failed (%s): %s" % (type(err).__name__, one_line(err)))
        error = str(err) if type(err) is ValueError else "LED Studio could not create the ZIP archive."
    expiry = threading.Timer(600, bulk_expire_export, args=(token,))
    expiry.daemon = True
    with BULK_EXPORT_LOCK:
        job["expiry"] = expiry
        if output is None:
            job["error"] = error
        else:
            job["output"] = output
        expiry.start()


def bulk_replace_fields(destination, source, keys):
    for key in keys:
        destination.pop(key, None)
    destination.update(bulk_fields(source, keys))


def bulk_check(ok, label):
    if not ok:
        raise ValueError("Invalid " + label + " in the bulk archive.")


def bulk_device_address(address):
    ip, marker, area = address.partition("#")
    parsed = ipaddress.ip_address(ip)
    return (parsed.version == 4 and parsed.is_private and not parsed.is_unspecified and not parsed.is_multicast
            and (not marker or BULK_DESIGN.fullmatch(area)))


def bulk_validate_map(value):
    bulk_check(isinstance(value, dict), "map")
    count, coords, devices = value.get("ledCount"), value.get("coords"), value.get("devices")
    bulk_check(type(count) is int and 0 <= count <= 80000 and isinstance(coords, list) and len(coords) == 3 * count
               and all(type(v) in (int, float) and math.isfinite(v) for v in coords)
               and isinstance(devices, list) and len(devices) <= 16, "map")
    offset = 0
    for device in devices:
        bulk_check(isinstance(device, dict) and isinstance(device.get("name"), str)
                   and type(device.get("leds")) is int and device["leds"] > 0
                   and device.get("offset") == offset, "map device")
        offset += device["leds"]
    bulk_check(offset == count, "map device count")


def bulk_install_plan(archive, objects, actions=None):
    """Plan the selected replacements and merges without changing any file."""
    actions = actions or {}
    objects = [(row, files) for row, files in objects if actions.get(row["type"]) != "skip"]
    overwrite = {row["type"] for row, _ in objects if actions.get(row["type"]) == "overwrite"}
    registry = installed_data(REGISTRY)
    if registry is None:
        old = installed_data(os.path.join(MAIN_DATA, "remote-state.json")) or {}
        registry = {"scenes": [{"id": "main", "name": str(old.get("title") or "My lights").strip()[:40]}], "sync": {}}
    previous_scenes = {row["id"]: row for row in registry["scenes"]}
    scenes = {} if "scene" in overwrite else previous_scenes.copy()
    sync = {} if "scene" in overwrite else registry.get("sync", {})
    if isinstance(sync, list):
        sync = dict.fromkeys(sync, 1)
    updates, configs, touched, source_names = {}, {}, set(), set()
    imported_scenes = []
    for row, _ in objects:
        if row["type"] == "scene":
            sid = row.get("scene")
            bulk_check(isinstance(sid, str) and SCENE_ID.fullmatch(sid) and len(row["name"]) <= 40
                       and sid not in configs, "scene")
            value = row["data"]
            bulk_check(isinstance(value, dict) and isinstance(value.get("config"), dict)
                       and isinstance(value["config"].get("controllers"), list)
                       and all(isinstance(device, dict) for device in value["config"]["controllers"]), "scene configuration")
            config = bulk_config(value["config"])
            devices = config["controllers"]
            bulk_check(len(devices) <= 16 and all(
                isinstance(d.get("ip"), str) and bulk_device_address(d["ip"])
                and isinstance(d.get("name"), str) and type(d.get("leds")) is int and 1 <= d["leds"] <= 5000
                for d in devices), "device configuration")
            group = value.get("group")
            bulk_check(group is None or type(group) is int and 1 <= group <= 9, "sync group")
            scenes[sid] = {"id": sid, "name": row["name"]}
            if group is None:
                sync.pop(sid, None)
            else:
                sync[sid] = group
            configs[sid] = config
            imported_scenes.append(sid)
    if configs:
        owners = set()
        for sid in scenes:
            path, _, _ = scene_files(sid, create=False)
            config = configs[sid] if sid in configs else installed_data(path) or {}
            for device in config.get("controllers", []):
                ip = device["ip"]
                if ip in owners:
                    raise ValueError("A device would belong to more than one scene. Resolve the duplicate setup before importing.")
                owners.add(ip)
        ordered = list(dict.fromkeys([*imported_scenes, *scenes]))
        updates[REGISTRY] = {"scenes": [scenes[sid] for sid in ordered], "sync": sync}

    def edit(path, initial=None):
        if path not in updates:
            updates[path] = installed_data(path)
            if updates[path] is None:
                updates[path] = {} if initial is None else initial
        return updates[path]

    files_to_install = {}
    skipped = 0
    effects = os.path.join(HERE, "studio", "my-effects")
    if "setting" in overwrite:
        bulk_replace_fields(edit(SETTINGS, settings()), {}, BULK_SERVER_KEYS)
        bulk_replace_fields(edit(BUILDER), {}, BULK_BUILDER_KEYS)
    if "arrangement" in overwrite:
        edit(BUILDER)["saved"] = {}
    if "playlist" in overwrite:
        edit(PLAYLISTS)["playlists"] = []
    if "category" in overwrite:
        edit(CATEGORIES).update(categories=[], effects={})
    if "effect" in overwrite:
        for path in Path(effects).glob("*.js"):
            if BULK_EFFECT.fullmatch(path.stem):
                files_to_install[str(path)] = None
    for sid in {*previous_scenes, *scenes}:
        _, layout, home = scene_files(sid, create=False)
        memory = os.path.join(home, "remote-state.json")
        if os.path.isfile(memory):
            if "setting" in overwrite:
                bulk_replace_fields(edit(memory), {}, BULK_REMOTE_KEYS)
            if "schedule" in overwrite:
                edit(memory).pop("schedule", None)
        if "map" in overwrite:
            for which in BULK_MAPS:
                path = bulk_map_path(layout, which)
                if os.path.isfile(path):
                    files_to_install[path] = None
        if "effect" in overwrite:
            for path in (Path(home) / "library").glob("*.json"):
                if BULK_DESIGN.fullmatch(path.stem):
                    files_to_install[str(path)] = None
                    files_to_install.update(dict.fromkeys(bulk_effect_files(home, path.stem).values()))
    for row, files in objects:
        kind, name, value, sid, identity = (
            row["type"], row["name"], row["data"], row.get("scene"), row.get("id"))
        bulk_check(sid is None or isinstance(sid, str) and SCENE_ID.fullmatch(sid), "scene identifier")
        bulk_check(identity is None or isinstance(identity, str), "object identifier")
        key = (kind, sid, identity if identity is not None else name.casefold() if sid is None else None)
        bulk_check(key not in touched and (kind == "effect" or not files), "duplicate object or attachment")
        touched.add(key)
        if sid is not None and sid not in scenes:
            if kind == "effect" and kind not in overwrite:
                skipped += 1
                continue
            raise ValueError('“%s” needs its scene. Include that scene in the archive and import selection.' % name)
        if sid:
            config, layout, home = scene_files(sid, create=False)
            memory = os.path.join(home, "remote-state.json")
        if kind == "scene":
            updates[config] = configs[sid]
        elif kind == "map":
            bulk_check(sid and identity in BULK_MAPS, "map identifier")
            bulk_validate_map(value)
            updates[bulk_map_path(layout, identity)] = value
        elif kind == "setting":
            bulk_check(isinstance(value, dict), "settings")
            if sid and identity == "remote":
                for field in ("hidden", "favorites"):
                    bulk_check(field not in value or isinstance(value[field], list)
                               and all(isinstance(item, str) for item in value[field]), "Remote settings")
                playlist = value.get("playlist")
                bulk_check(playlist is None or isinstance(playlist, dict) and isinstance(playlist.get("ids", []), list),
                           "Remote playlist settings")
                bulk_check(value.get("library") is None or isinstance(value["library"], str)
                           and BULK_DESIGN.fullmatch(value["library"]), "last Remote effect")
                local = edit(memory, {"playing": False})
                if actions.get(kind) == "merge":
                    local.update(bulk_fields(value, BULK_REMOTE_KEYS))
                else:
                    bulk_replace_fields(local, value, BULK_REMOTE_KEYS)
            elif sid is None and identity == "server":
                ports, hosts = value.get("ports"), value.get("hosts")
                bulk_check(ports is None or isinstance(ports, dict) and all(valid_port(ports.get(k)) for k in ("remote", "studio")),
                           "server ports")
                bulk_check(hosts is None or isinstance(hosts, list) and len(hosts) <= 12 and all(
                    isinstance(host, str) and re.fullmatch(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*", host) for host in hosts), "server host names")
                bulk_check(value.get("detail") is None or type(value["detail"]) is bool, "logging setting")
                edit(SETTINGS, settings()).update(bulk_fields(value, BULK_SERVER_KEYS))
            elif sid is None and identity == "builder":
                bulk_check(isinstance(value.get("objects", {}), dict) and isinstance(value.get("bends", {}), dict)
                           and isinstance(value.get("out", []), list)
                           and all(isinstance(item, str) for item in value.get("out", [])), "Scene Builder settings")
                local = edit(BUILDER)
                if actions.get(kind) == "merge":
                    local.update(bulk_fields(value, BULK_BUILDER_KEYS))
                else:
                    bulk_replace_fields(local, value, BULK_BUILDER_KEYS)
            else:
                bulk_check(False, "settings identifier")
        elif kind == "schedule":
            bulk_check(sid and isinstance(value, list) and len(value) <= 20 and all(
                isinstance(timer, dict) and isinstance(timer.get("time"), str)
                and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", timer["time"])
                and timer.get("action") in ("on", "off") for timer in value), "schedule")
            edit(memory)["schedule"] = value
        elif kind == "arrangement":
            bulk_check(sid is None and builder_name(name) == name and isinstance(value, dict), "arrangement")
            kept = edit(BUILDER).setdefault("saved", {})
            kept[name] = value
            bulk_check(len(kept) <= MOST_KEPT, "number of arrangements")
        elif kind == "playlist":
            bulk_check(sid is None and identity and LIST_ID.fullmatch(identity) and isinstance(value, dict)
                       and value.get("id") == identity and value.get("name") == name and len(name) <= 40
                       and isinstance(value.get("effects"), list) and isinstance(value.get("ids"), list)
                       and len(value["effects"]) == len(value["ids"]) <= 200
                       and all(isinstance(v, str) and BULK_DESIGN.fullmatch(v) for v in value["ids"])
                       and all(isinstance(v, str) and bool(v.strip()) and len(v) <= 60 for v in value["effects"]), "playlist")
            kept = edit(PLAYLISTS, {"playlists": []})["playlists"]
            index = next((i for i, item in enumerate(kept) if item["id"] == identity), len(kept))
            kept[index:index + 1] = [value]
            bulk_check(len(kept) <= 50, "number of playlists")
        elif kind == "category":
            bulk_check(sid is None and 0 < len(name) <= 24 and isinstance(value, list) and all(
                isinstance(effect, str) and 0 < len(effect) <= 60 for effect in value), "category")
            defaults = read_json(CATEGORY_DEFAULTS)
            kept = edit(CATEGORIES, tidy_categories(defaults) or {"categories": [], "effects": {}})
            for key, offered_names in (("seeded", offered(defaults)), ("seeded_categories", offered(defaults, "later_categories")),
                                       ("retired", RETIRED_CATEGORIES)):
                kept[key] = sorted(set(offered(kept, key)) | set(offered_names))
            names, assignments = kept["categories"], kept.setdefault("effects", {})
            current = next((n for n in names if n.casefold() == name.casefold()), None)
            if current is None:
                names.append(name)
            for effect in list(assignments):
                assignments[effect] = [n for n in assignments[effect] if n != current]
                if not assignments[effect]:
                    del assignments[effect]
            for effect in value:
                assignments.setdefault(effect, []).append(current or name)
            bulk_check(len(names) <= 30, "number of categories")
        elif sid is None:
            bulk_check(identity == name and BULK_EFFECT.fullmatch(name) and files.keys() == {"source"}, "effect script")
            bulk_check(bool(archive.read(files["source"]).decode("utf-8-sig").strip()), "effect script")
            path = os.path.join(effects, name + ".js")
            if not os.path.exists(path):
                for earlier in Path(effects).glob("*.js"):
                    if earlier.stem.casefold() == name.casefold():
                        files_to_install[str(earlier)] = None
            files_to_install[path] = files["source"]
            source_names.add(name.casefold())
        else:
            bulk_check(identity and BULK_DESIGN.fullmatch(identity) and isinstance(value, dict)
                       and value.get("id") == identity and value.get("name") == name and "source" not in files
                       and type(value.get("frames")) is int and value["frames"] > 0
                       and type(value.get("fps")) in (int, float) and 0 < value["fps"] <= 60, "effect recording")
            frames = files.get("frames")
            if frames:
                bulk_check(not value.get("sourceOnly") and frames.file_size >= value["frames"] * 3
                           and frames.file_size % value["frames"] == 0, "effect frames")
            else:
                bulk_check(value.get("sourceOnly") is True and value.get("members") == [] and "script" in files, "effect source")
            for role, path in bulk_effect_files(home, identity).items():
                files_to_install[path] = files.get(role)
            updates[os.path.join(home, "library", identity + ".json")] = value
    if source_names:
        deleted = os.path.join(effects, ".deleted")
        try:
            names = Path(deleted).read_text(encoding="utf-8").splitlines(keepends=True)
        except FileNotFoundError:
            names = []
        kept = [name for name in names if name.strip().casefold() not in source_names]
        if kept != names:
            files_to_install[deleted] = "".join(kept).encode()
    result = {"objects": len(objects) - skipped, "skipped": skipped}
    if not result["objects"]:
        raise ValueError("No importable objects match the filters. Include the scenes for scene-specific recordings.")
    files_to_install.update({path: bulk_transfer.encode(value) for path, value in updates.items()})
    return files_to_install, result


def bulk_filters(query):
    types = set(query.get("type", []))
    name = query.get("name", [""])[0].strip()
    if not types <= set(bulk_transfer.TYPES) or len(name) > 160:
        raise ValueError("The bulk transfer filters are invalid.")
    return sorted(types), name.casefold()


def bulk_result(result):
    if result["skipped"]:
        result["warning"] = "%d effect recording(s) skipped because their scenes are missing." % result["skipped"]
    return result


def bulk_import_plan(archive):
    selection = json.loads(archive.comment)
    if isinstance(selection, dict):
        objects = bulk_transfer.read_archive(archive, ([], ""))
        if "objects" in selection:
            bits = bytes.fromhex(selection["objects"])
            bulk_check(len(bits) == (len(objects) + 7) // 8, "import selection")
            objects = [item for index, item in enumerate(objects) if bits[index // 8] & (1 << (index % 8))]
        actions = selection["actions"]
    else:
        objects = bulk_transfer.read_archive(archive, selection)
        actions = None
    log("Bulk import validated the ZIP manifest. Planning changes for %d selected objects." % len(objects))
    return bulk_install_plan(archive, objects, actions)


def bulk_failure(message):
    log(message)
    try:
        write_json(BULK_STATUS, {"state": "failed", "error": message})
    except OSError:
        log("The bulk import result could not be saved.")


def bulk_apply_pending():
    """Apply the queued archive after claiming the server ports, before loading scene engines."""
    if not os.path.isfile(BULK_PENDING):
        return False
    began = time.monotonic()
    log("Bulk import found a queued ZIP at startup. Building the installation plan.")
    try:
        with zipfile.ZipFile(BULK_PENDING) as archive:
            changes, result = bulk_import_plan(archive)
            status = bulk_result(dict(result, state="applied"))
            changes[BULK_STATUS] = bulk_transfer.encode(status)
            log("Bulk import staging %d file changes for %d objects (%d skipped)." %
                (len(changes), result["objects"], result["skipped"]))
            bulk_transfer.install(archive, changes)
    except OSError as err:
        log("Bulk import filesystem error (%s): %s" % (type(err).__name__, one_line(err)))
        bulk_failure("Bulk import could not be installed. Check disk space and permissions.")
        return False
    except BULK_ERRORS as err:
        log("Bulk import could not be applied (%s): %s" % (type(err).__name__, one_line(err)))
        bulk_failure("Bulk import could not be applied. Check the archive and the destination scenes.")
        return False
    try:
        os.remove(BULK_PENDING)
    except OSError:
        bulk_failure("The import was applied, but LED Studio could not remove the queued archive. Check data folder permissions.")
    log("Bulk import applied %d objects (%d skipped) in %.2f seconds." %
        (result["objects"], result["skipped"], time.monotonic() - began))
    return True


class Front(BaseHTTPRequestHandler):
    """Process server requests, such as PIN and scene-list requests.
    Send other requests to the engine of the selected scene.
    """
    server_version = "LEDStudio/17"

    def _send(self, status, body, content_type="application/json; charset=utf-8", session=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        if status >= 400:                               # Log the response text for a refusal or failure.
            said = body.decode("utf-8", "replace") if isinstance(body, bytes) else json.dumps(body)
            log("Answered %d to %s %s from %s: %s" % (status, self.command, one_line(self.path, 200), self.client_address[0], one_line(said, 300)),
                detail=status in (401, 503) or (status == 404 and self.command == "GET"))
        self.send_response(status)
        if session:                                     # Save the device session after PIN entry or setup.
            self.send_header("Set-Cookie", "%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax" % (PIN_COOKIE, session, SESSION_SECONDS))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _cookie(self, wanted):
        for piece in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = piece.strip().partition("=")
            if name == wanted:
                return value
        return None

    def _live_log(self, path):
        try:
            cursor, lines = read_live_log(None)
        except OSError:
            self._send(503, {"error": "The server could not open its log file."})
            return
        self.close_connection = True
        self.connection.settimeout(10)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        token = self._cookie(PIN_COOKIE)
        heartbeat = 0
        try:
            while not BULK_RESTART.is_set() and (not pin_guards(path) or session_ok(token)):
                batch = b"".join(json.dumps({"line": line}).encode() + b"\n" for line in lines)
                now = time.monotonic()
                if batch or now >= heartbeat:
                    self.wfile.write(batch or b'{"heartbeat":true}\n')
                    heartbeat = now + 5
                if BULK_RESTART.wait(0.5):
                    break
                cursor, lines = read_live_log(cursor)
        except (OSError, RecoveryError):
            # Once headers are sent, closing the stream lets the client reconnect.
            return

    def _json(self, limit):
        """Return the request body as a dictionary, or None.
        Keep the raw bytes in self.body_read for the scene engine.
        """
        length = int(self.headers.get("Content-Length") or 0)
        self.body_read = self.rfile.read(length) if 0 < length <= limit else b""
        try:
            body = json.loads(self.body_read or b"{}")
        except ValueError:
            return None
        return body if isinstance(body, dict) else None

    def _own_page(self):
        """Allow changes to server settings only from the Studio page."""
        origin = self.headers.get("Origin")
        return not origin or urllib.parse.urlsplit(origin).netloc == self.headers.get("Host")

    def _scene(self, studio):
        """Return the selected scene, or the first scene if there is no selection.
        Studio uses X-Scene to select a scene for one request during group publication.
        """
        return scene_named(self.headers.get("X-Scene")) or scene_named(self._cookie("led_studio_scene" if studio else "led_scene")) or SCENES[0]

    def _bulk_download(self, filters, keys=None):
        if keys is None:
            log("Bulk export scanning object types %s (name filter %s)." %
                (", ".join(filters[0] or bulk_transfer.TYPES), "active" if filters[1] else "inactive"))
        else:
            log("Bulk export scanning for %d selected objects." % len(keys))
        with tempfile.TemporaryFile(dir=MAIN_DATA) as output:
            bulk_snapshot(output, filters, keys)
            self._bulk_send_zip(output)

    def _bulk_send_zip(self, output):
        size = output.tell()
        output.seek(0)
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", 'attachment; filename="led-studio-%s.zip"' % time.strftime("%Y-%m-%d"))
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        log("Bulk export sending %d ZIP bytes." % size)
        try:
            shutil.copyfileobj(output, self.wfile)
        except (ConnectionError, TimeoutError):
            log("Bulk export download connection ended before the ZIP was sent.")
            raise
        log("Bulk export sent %d ZIP bytes." % size)

    def _bulk_export_job(self, token, download):
        with BULK_EXPORT_LOCK:
            job = BULK_EXPORTS.get(token, {})
            output = job.get("output")
            error = job.get("error")
            if error is not None or (download and output is not None):
                BULK_EXPORTS.pop(token)
                job["expiry"].cancel()
        if not job:
            self._send(404, {"error": "This export has expired. Start a new export."})
        elif error is not None:
            self._send(400, {"error": error})
        elif download:
            if output is None:
                self._send(409, {"error": "The ZIP archive is still being created."})
                return
            with output:
                self._bulk_send_zip(output)
        else:
            self._send(200, {"ready": output is not None})

    def _bulk_upload(self, path):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= bulk_transfer.MAX_ZIP:
            self._send(413, {"error": "Choose a ZIP archive up to 1 GiB."})
            return False
        total = length
        began = time.monotonic()
        next_report = began + 5
        log("Bulk import receiving %d ZIP bytes." % total)
        with open(path, "wb") as output:
            while length:
                data = self.rfile.read(min(length, 1024 * 1024))
                if not data:
                    raise ValueError("The archive upload ended early.")
                output.write(data)
                length -= len(data)
                now = time.monotonic()
                if length and now >= next_report:
                    log("Bulk import received %d of %d ZIP bytes." % (total - length, total))
                    next_report = now + 5
        log("Bulk import received %d ZIP bytes in %.2f seconds." % (total, time.monotonic() - began))
        return True

    def _bulk_queue(self, path, selection):
        began = time.monotonic()
        log("Bulk import validating the selection and checking destination data.")
        with zipfile.ZipFile(path, "a") as archive:
            archive.comment = bulk_transfer.encode(selection)
            with SETUP_LOCK, LOCK:
                changes, result = bulk_import_plan(archive)
                config = json.loads(changes[MAIN_CONFIG]) if MAIN_CONFIG in changes else None
                stored = json.loads(changes[SETTINGS]) if SETTINGS in changes else None
                _, studio = saved_ports(config, stored)
            assets = [content for content in changes.values() if isinstance(content, zipfile.ZipInfo)]
            log("Bulk import planned %d file changes. Verifying %d attachments (%d uncompressed bytes)." %
                (len(changes), len(assets), sum(asset.file_size for asset in assets)))
            for asset in assets:
                with archive.open(asset) as stream:
                    while stream.read(1024 * 1024):
                        pass
        status = bulk_result(dict(result, state="queued", studio=studio))
        write_json(BULK_STATUS, status)
        os.replace(path, BULK_PENDING)
        log("Bulk import queued %d objects (%d skipped) in %.2f seconds. Waiting for restart." %
            (result["objects"], result["skipped"], time.monotonic() - began))
        return dict(status, pending=True)

    def _bulk_transfer(self):
        global BULK_DRAFT_TOKEN
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            if self.command == "GET":
                if "export" in query:
                    self._bulk_export_job(query["export"][0], "download" in query)
                elif "download" in query:
                    self._bulk_download(bulk_filters(query))
                elif "inventory" in query:
                    rows = []
                    bulk_scan(set(bulk_transfer.TYPES), lambda row, files: rows.append(
                        bulk_fields(row, ("type", "name", "scene", "id"))))
                    self._send(200, {"objects": bulk_inventory(rows)})
                else:
                    result = read_dict(BULK_STATUS)
                    if os.path.isfile(BULK_PENDING):
                        result.update(pending=True, restarting=BULK_RESTART.is_set())
                    elif result.get("state") == "queued":
                        result = {}
                    self._send(200, result)
                return
            if not self._own_page():
                self._send(403, {"error": "Open LED Studio to manage bulk transfers."})
                return
            if self.command == "POST" and ("download" in query or "export" in query):
                body = self._json(bulk_transfer.MAX_MANIFEST) or {}
                keys = body.get("objects")
                if (not isinstance(keys, list) or not 0 < len(keys) <= bulk_transfer.MAX_OBJECTS
                        or not all(isinstance(key, str) and isinstance(parts := json.loads(key), list)
                                   and len(parts) == 3 and parts[0] in bulk_transfer.TYPES for key in keys)):
                    raise ValueError("Select at least one object to export.")
                if "export" not in query:
                    self._bulk_download(([], ""), set(keys))
                    return
                with BULK_EXPORT_LOCK:
                    if len(BULK_EXPORTS) >= 4:
                        token = None
                    else:
                        token = secrets.token_urlsafe(24)
                        job = BULK_EXPORTS[token] = {"expiry": None}
                        worker = threading.Thread(target=bulk_prepare_export, args=(token, job, set(keys)), daemon=True)
                        try:
                            worker.start()
                        except RuntimeError:
                            BULK_EXPORTS.pop(token)
                            raise
                if token is None:
                    self._send(429, {"error": "Too many exports are in progress. Try again shortly."})
                else:
                    self._send(202, {"token": token})
                return
            if self.command == "DELETE":
                with BULK_LOCK:
                    if BULK_RESTART.is_set():
                        self._send(409, {"error": "LED Studio is restarting."})
                        return
                    Path(BULK_PENDING).unlink(missing_ok=True)
                    Path(BULK_STATUS).unlink(missing_ok=True)
                    log("Bulk import queue cleared.")
                self._send(200, {})
                return
            if self.command != "POST":
                self._send(405, {"error": "Unsupported bulk transfer request."})
                return
            if "restart" in query:
                with BULK_LOCK:
                    if not os.path.isfile(BULK_PENDING):
                        self._send(409, {"error": "Queue an import before restarting."})
                        return
                    self._send(202, read_dict(BULK_STATUS))
                    BULK_RESTART.set()
                    log("Bulk import restart requested.")
                return
            if "apply" in query:
                body = self._json(1024 * 1024) or {}
                actions = body.get("actions")
                if (not isinstance(actions, dict) or not actions or not actions.keys() <= set(bulk_transfer.TYPES)
                        or any(action not in BULK_ACTIONS for action in actions.values())):
                    raise ValueError("Choose an import action for each object type.")
                with BULK_LOCK:
                    if os.path.exists(BULK_PENDING):
                        self._send(409, {"error": "An import is already queued. Restart to apply it or cancel it first."})
                        return
                    if not BULK_DRAFT_TOKEN or body.get("token") != BULK_DRAFT_TOKEN:
                        self._send(409, {"error": "This archive selection expired. Choose the ZIP again."})
                        return
                    with zipfile.ZipFile(BULK_DRAFT) as archive:
                        rows = bulk_transfer.read_archive(archive, ([], ""))
                    types = {row["type"] for row, _ in rows}
                    if actions.keys() != types:
                        raise ValueError("Choose an import action for each type in the ZIP.")
                    selection = {"actions": actions}
                    if "objects" in body:
                        indexes = body["objects"]
                        if (not isinstance(indexes, list) or len(indexes) > len(rows)
                                or any(type(i) is not int or not 0 <= i < len(rows) for i in indexes)):
                            raise ValueError("The import object selection is invalid.")
                        # Keep even the largest selection below the ZIP comment size limit.
                        bits = bytearray((len(rows) + 7) // 8)
                        for index in indexes:
                            bits[index // 8] |= 1 << (index % 8)
                        selection["objects"] = bits.hex()
                    status = self._bulk_queue(BULK_DRAFT, selection)
                    BULK_DRAFT_TOKEN = None
                    self._send(202, status)
                return
            with tempfile.TemporaryDirectory(dir=MAIN_DATA) as folder:
                upload = os.path.join(folder, "import.zip")
                if not self._bulk_upload(upload):
                    return
                with BULK_LOCK:
                    if os.path.exists(BULK_PENDING):
                        self._send(409, {"error": "An import is already queued. Restart to apply it or cancel it first."})
                        return
                    if "inspect" in query:
                        log("Bulk import inspecting the uploaded ZIP manifest.")
                        with zipfile.ZipFile(upload) as archive:
                            rows = bulk_transfer.read_archive(archive, ([], ""))
                        if not rows:
                            raise ValueError("The ZIP contains no objects.")
                        os.replace(upload, BULK_DRAFT)
                        BULK_DRAFT_TOKEN = secrets.token_urlsafe(24)
                        log("Bulk import found %d objects. Waiting for the import selection." % len(rows))
                        self._send(200, {"token": BULK_DRAFT_TOKEN, "objects": bulk_inventory([row for row, _ in rows])})
                    else:
                        self._send(202, self._bulk_queue(upload, bulk_filters(query)))
        except BULK_ERRORS as err:
            operation = "export" if "download" in query or "export" in query else "import"
            log("Bulk %s failed (%s): %s" % (operation, type(err).__name__, one_line(err)))
            message = str(err) if type(err) is ValueError else ""
            self._send(400, {"error": message or "The bulk archive is incomplete or invalid."})

    def _route(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        if BULK_RESTART.is_set() and path != "/studio/api/bulk-transfer":
            self._send(503, {"error": "LED Studio is restarting."})
            return
        if not SCENES:                                  # The first second of startup before scene loading.
            self._send(503, {"error": "Starting"})
            return
        if not host_allowed(self.headers.get("Host")):
            asked = one_line(self.headers.get("Host") or "", 80)
            self._send(403, ("LED Studio is opened by this computer's address or its name on your home network. "
                             "It was asked for as %s, which it does not know. If that is a name of your own for this "
                             "computer: open LED Studio by the computer's address, and on its Advanced page add %s under "
                             "\"Other names this server is opened by\". (Or start the server with  --hosts %s .)"
                             % (asked, asked.rsplit(":", 1)[0], asked.rsplit(":", 1)[0])).encode("utf-8"), "text/plain; charset=utf-8")
            return
        studio = path == "/studio" or path.startswith("/studio/")
        if studio and self.server.server_address[1] != PORTS["studio"]:
            self._send(404, b"Not found", "text/plain; charset=utf-8")      # Studio uses a separate port.
            return
        if pin_guards(path) and not session_ok(self._cookie(PIN_COOKIE)):
            if self.command == "GET" and path in PAGES:         # Show the PIN keypad in place of the requested page.
                with open(os.path.join(HERE, "lock.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            else:
                self._send(401, {"error": "pin"})
            return
        if path == "/studio/api/bulk-transfer":
            self._bulk_transfer()
            return
        if path in ("/api/frame-rate", "/studio/api/frame-rate"):
            scene = scene_named(self.headers.get("X-Scene"))
            if not scene:
                self._send(409, {"error": "Choose a scene that is still available."})
            elif self.command == "GET" or (self.command == "POST" and self._own_page()):
                engine = scene["engine"]
                try:
                    change = (self._json(2048) or {}) if self.command == "POST" else None
                    self._send(200, engine.frame_rate_settings(change))
                except engine.MapChanged as err:
                    self._send(409, {"error": str(err)})
                except engine.StudioError as err:
                    self._send(400, {"error": str(err)})
                except OSError:
                    self._send(500, {"error": "Could not save the frame rate."})
            else:
                self._send(403, {"error": "Forbidden"})
            return
        if path in ("/api/exclusions", "/studio/api/exclusions"):
            scene = scene_named(self.headers.get("X-Scene"))
            if self.command == "GET" and studio and "X-Scene" not in self.headers:
                self._send(200, {"devices": [d for s in SCENES for d in s["engine"].exclusion_devices()]})
            elif not scene:
                self._send(409, {"error": "Choose a scene that is still available."})
            elif self.command == "GET":
                self._send(200, {"devices": scene["engine"].exclusion_devices()})
            elif self.command == "POST" and self._own_page():
                engine = scene["engine"]
                try:
                    self._send(200, engine.edit_exclusions(self._json(2048) or {}))
                except (engine.StudioError, engine.ControllerError) as err:
                    self._send(400, {"error": str(err)})
                except OSError:
                    self._send(500, {"error": "Could not save the device settings."})
            else:
                self._send(403, {"error": "Forbidden"})
            return
        if path == "/api/map/targets" and self.command == "GET":
            self._send(200, {"scenes": [s["engine"].map_about() for s in SCENES if s["engine"].CONTROLLERS]})
            return
        if path == "/api/secure" and self.command == "GET":       # Report the secure Remote port and whether this connection uses it.
            self._send(200, {"port": SECURE["port"], "secure": self.server.server_address[1] == SECURE["port"] and bool(SECURE["port"])})
            return
        if path == "/api/unlock" and self.command == "POST":
            pin = (self._json(200) or {}).get("pin")
            problem = try_pin(self.client_address[0], pin) if pin_record() else None
            if problem:
                self._send(403, {"error": problem})
            else:
                self._send(200, {"ok": True}, session=new_session() if pin_record() else None)
            return
        if path in ("/api/clientlog", "/studio/api/clientlog"):    # Browser error report.
            body = self._json(8000) if self.command == "POST" else None
            if body is not None:
                note_page(self, body, studio)
            self._send(200 if body is not None else 400, {"ok": body is not None})
            return
        if path == "/studio/api/logs/stream":
            if self.command == "GET":
                self._live_log(path)
            else:
                self._send(405, {"error": "Use GET to stream the log."})
            return
        if path == "/studio/api/logging":
            if self.command == "POST":
                body = self._json(400) if self._own_page() else None
                if body is None or not isinstance(body.get("detail"), bool):
                    self._send(400, b"Bad request.", "text/plain; charset=utf-8")
                    return
                keep_settings(detail=body["detail"])
                log("Detailed logging switched %s by %s" % ("on" if body["detail"] else "off", self.client_address[0]))
                set_detail(body["detail"])
            self._send(200, {"detail": LOG["detail"], "folder": LOG_DIR, "version": VERSION_SHOWN, "working": LOG["file"] is not None})
            return
        if path == "/studio/api/report" and self.command == "GET":
            data = report().encode("utf-8")
            log("A problem report was downloaded by %s" % self.client_address[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="led-studio-report-%s.txt"' % time.strftime("%Y%m%d-%H%M"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/schedule":
            body = self._json(60000) if self.command == "POST" and self._own_page() else None
            if not isinstance(body, dict) or not self.headers.get("X-Scene") or not body.get("revision"):
                self._send(400, {"error": "Reload the page before changing the schedule."})
                return
            sid = self.headers["X-Scene"]
            with LOCK:
                change = dict(scene=sid, revision=body["revision"], entries=body.get("entries"))
                problem = save_schedule({"changes": [change]})
                scene = scene_named(sid)
                result = {}
                if scene:
                    events = scene["engine"].saved_schedule()
                    result = dict(schedule=events, scheduleRevision=schedule_mark(scene, events))
            if problem:
                self._send(409 if result.get("scheduleRevision") != body["revision"] else 400,
                           dict(result, error=problem))
            else:
                self._send(200, result)
            return
        if path == "/studio/api/schedule":
            if self.command == "GET":
                with LOCK:
                    page = schedule_page()
                self._send(200, page)
                return
            body = self._json(60000) if self.command == "POST" and self._own_page() else None
            with LOCK:
                problem = (save_schedule(body) if isinstance(body, dict) and "changes" in body
                           else "Reload the schedule before editing it.")
                if not problem:
                    page = schedule_page()
            if problem:
                self._send(400, problem.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                self._send(200, page)
            return
        if path in ("/studio/api/playlists", "/api/playlists", "/studio/api/play"):
            # The server owns playlists for Studio and the Remote.
            # Only Studio can select the target scene or group for playback through these routes.
            if self.command == "GET" and not path.endswith("/play"):
                self._send(200, playlists_page())
                return
            body = self._json(60000) if self.command == "POST" and self._own_page() else None
            if not isinstance(body, dict):
                self._send(403 if not self._own_page() else 400, b"Bad request.", "text/plain; charset=utf-8")
                return
            receipt = {}
            if path.endswith("/play"):
                problem, which = play_on(body), None
            else:
                refused = may_delete(self) if isinstance(body.get("remove"), str) else None
                problem, which = (refused, None) if refused else change_playlists(body, receipt)
            if problem:
                self._send(409 if problem == PLAYLIST_CHANGED else 400, problem.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                self._send(200, dict(playlists_page(), saved=which, **receipt))
            return
        if path == "/studio/api/categories":
            if self.command == "GET":
                self._send(200, category_page(categories()))
                return
            raw = self._json(200000) if self.command == "POST" and self._own_page() else None
            wanted = tidy_categories(raw)
            refused = may_delete(self) if wanted is not None and len(wanted["categories"]) < len(categories()["categories"]) else None
            if wanted is None:
                self._send(400, b"Bad request.", "text/plain; charset=utf-8")
            elif refused:                               # Category deletion.
                self._send(403, refused.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                problem = save_categories(wanted, raw.get("rename"), raw.get("revision", ""))
                if problem:
                    self._send(409, problem.encode("utf-8"), "text/plain; charset=utf-8")
                else:
                    self._send(200, category_page(wanted))
            return
        if path == "/studio/api/room" and self.command == "GET":
            snapshot = room_snapshot(self._scene(True)["id"])
            if snapshot is None:
                self._send(409, {"error": "Could not read the current scene. Try again."})
            else:
                self._send(200, snapshot)
            return
        if path == "/studio/api/builder":
            if self.command == "GET":
                self._send(200, builder())
                return
            body = self._json(200000) if self.command == "POST" and self._own_page() else None
            refused = may_delete(self) if isinstance(body, dict) and "forget" in body else None
            if refused:                                 # Saved arrangement deletion.
                self._send(403, refused.encode("utf-8"), "text/plain; charset=utf-8")
                return
            problem = "Bad request." if not isinstance(body, dict) else save_builder(body)
            if problem:
                self._send(400, problem.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                saved = builder()
                for scene in list(SCENES):
                    if scene["id"] in saved["out"] and scene["engine"].STREAMER.current:
                        scene["engine"].leave_room()
                self._send(200, saved)
            return
        if path == "/studio/api/advanced":
            if self.command == "GET":
                self._send(200, port_settings())
                return
            body = self._json(4000) if self.command == "POST" and self._own_page() else None
            if body is None:
                self._send(403 if not self._own_page() else 400, b"Bad request.", "text/plain; charset=utf-8")
                return
            if "hosts" in body:                         # Additional host names.
                problem, reply = set_hosts(body["hosts"]), None
                reply = None if problem else port_settings()
            else:
                problem, reply = change_ports(body)
            if problem:
                self._send(502, problem.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                self._send(200, reply)
            return
        if path in ("/studio/api/mobile", "/studio/api/scenes", "/studio/api/sync"):
            if self.command == "GET":
                self._send(200, pin_settings() if path.endswith("mobile") else scene_list(self._scene(True)["id"]))
                return
            body = self._json(4000) if self.command == "POST" and self._own_page() else None
            if body is None:
                self._send(403 if not self._own_page() else 400, b"Bad request.", "text/plain; charset=utf-8")
            elif path.endswith("mobile") and pin_record() and not session_ok(self._cookie(PIN_COOKIE)) and (
                    try_pin(self.client_address[0], body.get("current")) if isinstance(body.get("current"), str) and body["current"] else True):
                self._send(403, b"Enter the current PIN to change it.", "text/plain; charset=utf-8")
            elif path.endswith("mobile"):
                problem, token = set_pin(body)
                if problem:
                    self._send(502, problem.encode("utf-8"), "text/plain; charset=utf-8")
                else:
                    self._send(200, pin_settings(), session=token)
            elif path.endswith("sync"):
                problem = set_sync(body.get("scene"), body.get("group"))
                if problem:
                    self._send(400, problem.encode("utf-8"), "text/plain; charset=utf-8")
                else:
                    self._send(200, scene_list(self._scene(True)["id"]))
            else:
                refused = may_delete(self) if isinstance(body.get("remove"), str) else None
                problem = refused or change_scenes(body)
                if problem:
                    self._send(403 if refused else 502, problem.encode("utf-8"), "text/plain; charset=utf-8")
                else:
                    self._send(200, scene_list(self._scene(True)["id"]))
            return
        if path == "/studio/api/protect":
            if self.command == "GET":
                self._send(200, {"on": bool(protect_record())})
                return
            body = self._json(400) if self.command == "POST" and self._own_page() else None
            problem = "Bad request." if body is None else set_protect(self, body)
            if problem:
                self._send(403, problem.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                self._send(200, {"on": bool(protect_record())})
            return
        if self.command == "DELETE" and path.startswith("/studio/api/my-effects/"):
            refused = may_delete(self)                  # Effect deletion.
            if refused:
                self._send(403, refused.encode("utf-8"), "text/plain; charset=utf-8")
                return
        studio = path == "/studio" or path.startswith("/studio/")
        if path == "/studio/api/setup/save" and self.command == "POST" and self._own_page():
            current = scene_named(self.headers["X-Scene"]) if "X-Scene" in self.headers else self._scene(True)
            body = self._json(4 * 1024 * 1024)
            self.body_read = None
            try:
                saved = save_setup(current, body)
            except ValueError as err:
                self._send(409, str(err).encode(), "text/plain; charset=utf-8")
                return
            self._send(200, saved)
            return
        else:
            # An explicit selection can disappear while an editor or camera is open.
            # Never redirect that work to the scene another tab happens to be controlling.
            if (self.command == "POST" and path in SYNCED_ACTIONS + ("/api/hide", "/api/favorite", "/api/ends")
                    and not self.headers.get("X-Scene")):
                self._send(409, {"error": "Reload the page and choose the lights again."})
                return
            if "X-Scene" in self.headers:
                scene = scene_named(self.headers["X-Scene"])
                if scene is None:
                    self._send(409, {"error": "This scene is no longer available. Choose the lights again."})
                    return
            else:
                scene = self._scene(studio)
            # Speed is shared directly and is saved on followers after the initiating write succeeds.
            if self.command == "POST" and path in SYNCED_ACTIONS and path != "/api/speed" and self._own_page():
                body = self._json(16384)                # Repeat the selection on each sync group member.
                if path == "/api/playlist" and isinstance(body, dict) and "ids" not in body:
                    guarded = timer_mirror(scene)
                    if isinstance(body.get("list"), str) and isinstance(body.get("on"), bool) and playlist_named(body["list"]):
                        self.current_action = guarded(path, body) or (lambda: False)
                    else:
                        self.current_action = lambda: False
                elif isinstance(body, dict):
                    self.current_action = mirror(scene, path, body)
        # Send other requests to the selected scene engine.
        self.__class__ = scene["engine"].Handler
        getattr(self, "do_" + self.command)()

    def route(self):
        """Route each request.
        Write full diagnostic details for an unhandled error to the log. Send an error response to the page.
        """
        began, asked = time.monotonic(), (self.command, self.path)
        try:
            self._route()
            if LOG["detail"] and not asked[1].endswith("/api/clientlog"):
                sent = getattr(self, "body_read", b"")
                # Log body data only for requests without PINs.
                sensitive = re.search(r"/(mobile|pin|protect|unlock|lock)\b", urllib.parse.unquote(asked[1]), re.I)
                with_it = "" if not sent or sensitive else " with " + logbook.safe_text(sent)
                log("%s %s %s%s -> %s in %d ms" % (self.client_address[0], asked[0], logbook.safe_path(asked[1]), with_it, getattr(self, "status_sent", "?"),
                                                 (time.monotonic() - began) * 1000), True, "request")
        except RecoveryError as err:
            log(str(err))
            self.__class__ = Front
            self._send(503, {"error": str(err)})
        except (ConnectionError, TimeoutError):
            log("%s went away before %s %s was answered (%d ms)" % (self.client_address[0], asked[0], logbook.safe_path(asked[1]), (time.monotonic() - began) * 1000), True, "request")
        except OSError:
            log("Could not read or save data for %s %s\n%s" % (self.command, logbook.safe_path(self.path, 200), traceback.format_exc()))
            self.__class__ = Front
            self._send(500, b"Could not read or save the data. Check disk space and file permissions.", "text/plain; charset=utf-8")
        except Exception:
            log("A request failed: %s %s from %s, %d ms in\n%s" % (self.command, logbook.safe_path(self.path, 200), self.client_address[0], (time.monotonic() - began) * 1000, traceback.format_exc()))
            try:
                self.__class__ = Front
                self._send(500, b"Something went wrong on the server. The details are in its log (LED Studio > Advanced > Problem report).", "text/plain; charset=utf-8")
            except Exception:
                pass

    do_GET = do_POST = do_PUT = do_DELETE = route

    def send_response(self, code, message=None):
        self.status_sent = code                         # Fields for the detailed request log.
        BaseHTTPRequestHandler.send_response(self, code, message)

    def log_message(self, fmt, *args):
        # Log server changes without the request body.
        # Detailed logging also includes read requests. See route().
        if not LOG["detail"] and self.command in ("POST", "PUT", "DELETE") and not self.path.endswith("/api/clientlog"):
            log("%s %s" % (self.client_address[0], one_line(logbook.safe_path(fmt % args), 300)), where="request")


def hand_back_all(seconds=15):
    """Stop streaming and release the lights for all scenes in parallel.
    Wait no longer than seconds for all scenes to complete.
    """
    def one(s):
        try:
            s["engine"].shutdown()
        except Exception:
            log("Scene %s could not hand its lights back:\n%s" % (s["id"], traceback.format_exc()))
    threads = [threading.Thread(target=one, args=(s,), daemon=True) for s in list(SCENES)]
    for t in threads:
        t.start()
    end = time.time() + seconds
    for t in threads:
        t.join(max(0.0, end - time.time()))


if __name__ == "__main__":
    if "--clear-pin" in sys.argv[1:]:               # Clear the PIN with python3 server.py --clear-pin.
        write_json(SETTINGS, dict(settings(clearing_pins=True), pin=None, sessions={}, protect=None))
        print("The PINs have been cleared: the mobile view and LED Studio are open again, and Preset Protection is off.")
        sys.exit(0)
    if "--reset-ports" in sys.argv[1:]:             # Reset unreachable ports with python3 server.py --reset-ports.
        keep_settings(ports=None)
        print("The ports chosen in LED Studio have been forgotten. Restart the server and both pages are back on port %d."
              % saved_ports()[0])
        sys.exit(0)
    if "--show-ports" in sys.argv[1:]:              # For install.sh, report the Remote port first, then the Studio port.
        print("%d %d" % saved_ports())
        sys.exit(0)
    open_log()
    try:
        settings()                  # Show the ports even if a command-line option overrides them.
        remote, studio = saved_ports()
    except RecoveryError as err:
        sys.exit(str(err))
    opened, problem = listen([remote, studio])              # Stop at startup if another instance is running.
    if problem and FIXED_PORT is None and (remote, studio) != (DEFAULT_PORT, DEFAULT_PORT):
        print(problem.replace(" Nothing was changed.", "") + " Using port %d for both pages instead." % DEFAULT_PORT, flush=True)
        remote = studio = DEFAULT_PORT
        opened, problem = listen([remote])
    if problem:
        # Report whether LED Studio or another program uses the port.
        print(problem.replace(" Nothing was changed.", "") + (" LED Studio is already running." if is_led_studio(remote) or is_led_studio(studio)
              else " Another program is using it. Close that program, or start LED Studio on another port:  server.py --port 8081"), flush=True)
        sys.exit(1)
    try:
        Path(BULK_DRAFT).unlink(missing_ok=True)
    except OSError as err:
        log("Could not remove the previous import draft: " + one_line(str(err)))
    if bulk_apply_pending():
        next_remote, next_studio = saved_ports()
        _, problem = listen([next_remote, next_studio])
        if problem:
            log("Imported ports could not be opened. Keeping the current ports. " + problem)
            keep_settings(ports={"remote": remote, "studio": studio})
            status = read_dict(BULK_STATUS)
            status["warning"] = " ".join(filter(None, (status.get("warning"),
                "The imported ports are unavailable. Studio kept its previous ports.")))
            write_json(BULK_STATUS, status)
        else:
            remote, studio = next_remote, next_studio
            stop_listening(set(LISTENERS) - {remote, studio})
    detail = settings().get("detail")
    if isinstance(detail, bool):
        set_detail(detail)
    PORTS["remote"], PORTS["studio"] = remote, studio
    open_secure(remote)
    try:
        with open(os.path.join(MAIN_DATA, "server.pid"), "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    try:
        load_scenes()
    except RecoveryError as err:
        sys.exit(str(err))
    for s in SCENES:
        lights = sum(c.leds for c in s["engine"].CONTROLLERS)
        print('Scene "%s": %s' % (s["name"], "%d lights on %d controllers" % (lights, len(s["engine"].CONTROLLERS)) if lights else "not set up yet"), flush=True)
    print("The Remote is on port %d; LED Studio on port %d at /studio/" % (remote, studio), flush=True)
    if SECURE["port"]:
        print("The Remote is also on the secure port %d (https), for mapping the lights with a phone's camera" % SECURE["port"], flush=True)
    else:
        print("No secure port (%s): mapping the lights with a phone's camera will not work" % (SECURE["why"] or "not opened"), flush=True)
    if not any(s["engine"].CONTROLLERS for s in SCENES):
        print("Not set up yet: open /studio/ in a computer's browser and follow the setup.", flush=True)
    # Stop on Ctrl+C, SIGTERM, or server.stop next to server.pid.
    # The Windows installer uses the stop file.
    # Release all lights from live control before the process exits.
    stop_file, leaving = os.path.join(MAIN_DATA, "server.stop"), threading.Event()
    try:
        os.remove(stop_file)
    except OSError:
        pass
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), lambda *_: leaving.set())
            except (ValueError, OSError):
                pass
    try:
        while not leaving.wait(0.5) and not BULK_RESTART.is_set():
            if os.path.exists(stop_file):
                break
    except KeyboardInterrupt:
        pass
    log("Stopping: handing the lights back")
    hand_back_all()
    for path in (stop_file, os.path.join(MAIN_DATA, "server.pid")):
        try:
            os.remove(path)
        except OSError:
            pass
    if BULK_RESTART.is_set() and not leaving.is_set() and not os.environ.get("LED_STUDIO_SERVICE"):
        try:
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])
        except OSError as err:
            log("Could not restart LED Studio: " + one_line(str(err)))
            sys.exit(1)
