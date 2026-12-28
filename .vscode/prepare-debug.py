"""Create the checkout's debug environment and install its requirements."""

import os
from pathlib import Path
import subprocess
import sys
import venv


def main():
    root = Path(__file__).resolve().parents[1]
    environment = root / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        if sys.version_info < (3, 11):
            print("Select Python 3.11 or newer in VS Code, then press F5 again.", file=sys.stderr)
            return 1
        venv.EnvBuilder(with_pip=True).create(environment)

    requirements = root / "led-studio" / "requirements.txt"
    return subprocess.run(
        [str(python), "-m", "pip", "--disable-pip-version-check", "install", "-r", str(requirements)],
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
