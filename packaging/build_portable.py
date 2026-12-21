"""Build a native standalone distribution on the target OS."""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
    "--onedir", "--name", "slyto", "--paths", str(root),
    "--collect-all", "universal_slicer", "--collect-all", "mcp",
    "--collect-all", "uvicorn", "--collect-all", "starlette",
    "--collect-all", "anyio", "--collect-all", "jsonschema",
    str(root / "packaging" / "slyto_entry.py"),
], cwd=root, check=True)
