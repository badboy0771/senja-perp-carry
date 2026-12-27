"""Senja Perp Carry: sandbox entrypoint for predicted-perps-week-01.

The make.fun grading sandbox is network-isolated and carries no secrets.
All it needs from this repository is PREDICTED.json, the bind-by-receipt
file that links this entry to the fresh predicted.gg agent
``senja-perp-carry``.  This program copies that file, byte for byte, from
the repository root (/bot in the sandbox) to /output/PREDICTED.json, so
two runs produce identical output.  The live trading strategy itself is
bot.py, which runs on the entrant's own machine during the race week.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    source = bot_dir / "PREDICTED.json"
    if not source.is_file():
        # Local run from the repository root: fall back to this file's folder.
        source = Path(__file__).resolve().parent / "PREDICTED.json"
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(source, output_dir / "PREDICTED.json")
    except OSError as exc:
        print(f"could not copy PREDICTED.json: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
