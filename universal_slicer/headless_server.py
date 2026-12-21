"""File-logged HTTP launcher for Windows interactive scheduled tasks."""
import argparse
import sys
from pathlib import Path

def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--http", type=int, required=True)
    args, _ = parser.parse_known_args()
    log = Path(args.workspace) / "headless-server.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists():
        log.replace(log.with_suffix(".previous.log"))
    with log.open("w", encoding="utf-8", buffering=1) as stream:
        sys.stdout = sys.stderr = stream
        try:
            from .server import main as serve
            serve()
        except Exception:
            import traceback
            traceback.print_exc()
            raise

if __name__ == "__main__":
    main()
