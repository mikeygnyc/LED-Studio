"""ZIP format and staged file writes for Studio's bulk transfer."""
import json
import os
import shutil
import tempfile
import zipfile
from contextlib import ExitStack
from pathlib import Path

FORMAT = "led-studio-bulk"
TYPES = ("setting", "effect", "map", "scene", "playlist", "schedule", "category", "arrangement")
MAX_ZIP = 1024 ** 3
MAX_CONTENT = 8 * 1024 ** 3
MAX_MANIFEST = 64 * 1024 ** 2
MAX_OBJECTS = 30000
PART_LIMITS = {"source": 2 * 1024 ** 2, "frames": 64 * 1024 ** 2, "script": 2 * 1024 ** 2,
               "settings": 300 * 1024, "preview": 3 * 1024 ** 2}


def encode(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()


def matches(row, filters):
    types, name = filters
    return (not types or row["type"] in types) and name in row["name"].casefold()


def object_key(row):
    return encode([row["type"], row.get("scene"), row.get("id", row["name"])]).decode()


def write_archive(output, objects):
    rows = []
    total = 0
    # The download cannot start until the ZIP is complete. Favor compression speed for large exports.
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for row, files in objects:
            parts = []
            for role, path in files.items():
                size = os.path.getsize(path)
                total += size
                if total > MAX_CONTENT or size > PART_LIMITS[role]:
                    raise ValueError("An effect or the archive exceeds the bulk transfer size limit.")
                archive.write(path, "objects/%d/%s" % (len(rows), role))
                parts.append(role)
            rows.append(dict(row, parts=parts))
        manifest = encode({"format": FORMAT, "version": 1, "objects": rows})
        if len(rows) > MAX_OBJECTS or len(manifest) > MAX_MANIFEST or total + len(manifest) > MAX_CONTENT:
            raise ValueError("The archive exceeds the bulk transfer size limit.")
        archive.writestr("manifest.json", manifest)
    if output.tell() > MAX_ZIP:
        raise ValueError("The archive exceeds the bulk transfer size limit.")


def read_archive(archive, filters):
    entries = archive.infolist()
    by_name = {entry.filename: entry for entry in entries}
    manifest = by_name.get("manifest.json")
    if (len(by_name) != len(entries) or not manifest or manifest.file_size > MAX_MANIFEST
            or sum(entry.file_size for entry in entries) > MAX_CONTENT):
        raise ValueError("The bulk archive is incomplete or exceeds the size limit.")
    bundle = json.loads(archive.read(manifest))
    if not isinstance(bundle, dict) or bundle.get("format") != FORMAT or bundle.get("version") != 1:
        raise ValueError("Choose an LED Studio bulk export ZIP.")
    rows = bundle.get("objects")
    if not isinstance(rows, list) or len(rows) > MAX_OBJECTS:
        raise ValueError("The bulk archive has an invalid object list.")
    expected, selected = {"manifest.json"}, []
    for index, row in enumerate(rows):
        if (not isinstance(row, dict) or row.get("type") not in TYPES
                or not isinstance(row.get("name"), str) or not 0 < len(row["name"]) <= 160
                or any(key in row and not isinstance(row[key], str) for key in ("id", "scene"))
                or not isinstance(row.get("parts"), list)):
            raise ValueError("The bulk archive has an invalid object.")
        files = {}
        for role in row["parts"]:
            if not isinstance(role, str) or role not in PART_LIMITS or role in files:
                raise ValueError("The bulk archive has an invalid attachment.")
            name = "objects/%d/%s" % (index, role)
            entry = by_name.get(name)
            if not entry or entry.file_size > PART_LIMITS[role] or entry.flag_bits & 1:
                raise ValueError("The bulk archive has a missing or invalid attachment.")
            expected.add(name)
            files[role] = entry
        if matches(row, filters):
            selected.append((row, files))
    if expected != by_name.keys():
        raise ValueError("The bulk archive has unexpected files.")
    return selected


def install(archive, changes):
    """Prepare payloads and rollback copies beside their destinations before replacing any file."""
    with ExitStack() as cleanup:
        scratch = {}
        prepared = []
        for path, content in changes.items():
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.parent not in scratch:
                scratch[path.parent] = Path(cleanup.enter_context(tempfile.TemporaryDirectory(
                    prefix=".bulk-", dir=path.parent)))
            folder = scratch[path.parent]
            new, old = folder / ("%d.new" % len(prepared)), folder / ("%d.old" % len(prepared))
            if content is not None:
                with new.open("wb") as output:
                    if isinstance(content, zipfile.ZipInfo):
                        with archive.open(content) as source:
                            shutil.copyfileobj(source, output)
                    else:
                        output.write(content)
            existed = path.exists()
            if existed:
                try:
                    os.link(path, old)
                except OSError:
                    shutil.copyfile(path, old)
            prepared.append((path, new if content is not None else None, old if existed else None))

        changed = []
        try:
            for path, new, old in prepared:
                if new is None:
                    path.unlink(missing_ok=True)
                else:
                    os.replace(new, path)
                changed.append((path, old))
        except OSError:
            for path, old in reversed(changed):
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    os.replace(old, path)
            raise
