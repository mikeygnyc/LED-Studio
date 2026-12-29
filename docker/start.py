"""Start LED Studio in a container.
The server uses studio/my-effects next to the Studio page.
A symbolic link connects that path to the persistent data folder.
The startup script offers each bundled effect one time. It keeps edits and does not restore deleted effects.
Run python start.py to prepare the effects and replace this process with the server.
Run python start.py --healthy for a health check. It exits with 0 if Studio replies or 1 if it does not.
"""
import http.client
import os
import shutil
import socket
import subprocess
import sys

APP = os.environ.get("LED_STUDIO_APP", "/app")
DATA = os.environ.get("LED_STUDIO_DATA", "/data")
BUNDLED = os.path.join(APP, "studio", "bundled-effects")
LINK = os.path.join(APP, "studio", "my-effects")
MINE = os.path.join(DATA, "my-effects")
OFFERED = os.path.join(DATA, "effects-offered.txt")     # the bundled effects that have already been copied in


def offer_effects():
    """Copy bundled effects that this data folder has not received. Return the number of copies."""
    os.makedirs(MINE, exist_ok=True)
    try:
        with open(OFFERED, encoding="utf-8") as f:
            offered = {line.strip() for line in f if line.strip()}
    except OSError:
        offered = set()
        manifest_exists = False
    else:
        manifest_exists = True
    pending = [
        name for name in sorted(os.listdir(BUNDLED))
        if name.endswith(".js") and name not in offered
    ]
    if manifest_exists and not pending:
        return 0
    added = 0
    for name in pending:
        if not os.path.exists(os.path.join(MINE, name)):
            shutil.copyfile(os.path.join(BUNDLED, name), os.path.join(MINE, name))
            added += 1
        offered.add(name)
    with open(OFFERED + ".tmp", "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(offered)) + "\n")
    os.replace(OFFERED + ".tmp", OFFERED)
    return added


def link_effects():
    """Use a symbolic link from the server's effects path to the data folder."""
    if os.path.islink(LINK):
        if os.path.realpath(LINK) == os.path.realpath(MINE):
            return
        os.remove(LINK)
    elif os.path.isdir(LINK):
        shutil.rmtree(LINK)
    os.symlink(MINE, LINK, target_is_directory=True)


def healthy():
    try:
        said = subprocess.run([sys.executable, os.path.join(APP, "server.py"), "--show-ports"], capture_output=True, text=True, timeout=10).stdout.split()
        port = int(said[1]) if len(said) == 2 else 8080
        # Identify LED Studio from the response name before you report a healthy server.
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            conn.request("GET", "/api/secure")
            return (conn.getresponse().getheader("Server") or "").startswith(("LEDStudio/", "Remote/"))
        finally:
            conn.close()
    except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException):
        return False


if __name__ == "__main__":
    if "--healthy" in sys.argv[1:]:
        sys.exit(0 if healthy() else 1)
    os.makedirs(DATA, exist_ok=True)
    added = offer_effects()
    link_effects()
    if added:
        print("%d effects that come with LED Studio were added to %s" % (added, MINE), flush=True)
    os.chdir(APP)
    server = os.path.join(APP, "server.py")
    os.execv(sys.executable, [sys.executable, server] + sys.argv[1:])
