"""Housekeeping: keep the repo lean without losing the learning loop.

    python scripts/prune.py --keep 120

Keeps the last N days of picks/history (default 120) and the rolling results
digest. Ratings and calibration are never touched — those are the model.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import config as C  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=int, default=120)
    a = ap.parse_args()
    cutoff = (date.today() - timedelta(days=a.keep)).isoformat()
    removed = 0
    for folder in (C.PICKS, C.HIST):
        for f in folder.glob("*.json"):
            if f.stem < cutoff:
                f.unlink()
                removed += 1
    print(f"pruned {removed} files older than {cutoff}")
    size = sum(f.stat().st_size for f in C.DATA.rglob("*.json")) / 1e6
    print(f"data/ now {size:.1f} MB")


if __name__ == "__main__":
    main()
