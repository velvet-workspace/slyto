"""Call existing SliceCraft capabilities without copying its implementation."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class SliceCraft:
    def __init__(self, executable: str | None):
        self.path = Path(executable).resolve() if executable else None
        self._tools = None

    @property
    def available(self) -> bool:
        return bool(self.path and self.path.is_file())

    def invoke(self, command: list[str], payload: dict | None = None) -> dict | list:
        if not self.available:
            raise RuntimeError("Existing SliceCraft CLI is not configured or available")
        try:
            cp = subprocess.run(
                [str(self.path), *command],
                input=json.dumps(payload) if payload is not None else None,
                text=True, encoding="utf-8", errors="replace", capture_output=True,
                timeout=120, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"SliceCraft command {command!r} timed out after 120 seconds"
            ) from exc
        except OSError as exc:
            raise RuntimeError(f"Cannot launch SliceCraft command {command!r}: {exc}") from exc
        try:
            result = json.loads(cp.stdout)
        except ValueError as exc:
            raise RuntimeError(f"SliceCraft returned invalid JSON (exit {cp.returncode}): {cp.stderr[-1000:]}") from exc
        if cp.returncode:
            raise RuntimeError(f"SliceCraft rejected the request: {result}")
        return result

    def tools(self) -> list[dict]:
        if self._tools is None:
            result = self.invoke(["commands"])
            if isinstance(result, list):
                pending = result
            else:
                pending = result.get("commands", result.get("tools", []))
            # Some builds return names in `commands`, with schemas via `help`.
            resolved = [self.invoke(["help", x]) if isinstance(x, str) else x for x in pending]
            self._tools = resolved
        return self._tools

    def call(self, name: str, arguments: dict) -> dict:
        if name not in {t["name"] for t in self.tools()}:
            raise ValueError("Unknown SliceCraft command")
        return self.invoke(["call", name, "-"], arguments)

    def provenance(self) -> dict:
        if not self.available:
            return {"available": False}
        return {"available": True, "path": str(self.path), "sha256": digest(self.path),
                "version": self.invoke(["--version"]), "implementation_reuse": "unchanged_existing_binary"}
