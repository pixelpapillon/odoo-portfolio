"""Verify an exported allocation evidence document using only the Python stdlib."""

import json
from pathlib import Path
import runpy
import sys


MODEL = Path(__file__).resolve().parents[1] / "addons/stock_allocation_workbench/models/proof.py"


def main():
    try:
        document = json.load(sys.stdin)
        verify = runpy.run_path(MODEL)["verify_snapshot"]
        error = verify(
            document["inputs"], document["totals"], document["rows"],
            document["strategy"], document["digest"],
        )
    except (KeyError, TypeError, ValueError):
        error = "malformed"
    print(json.dumps({"status": "invalid" if error else "verified", "code": error or "ok"}))
    return bool(error)


if __name__ == "__main__":
    raise SystemExit(main())
