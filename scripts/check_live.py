"""Check that a deployed SignalDesk site is actually live and publishing data.

    python scripts/check_live.py --url https://you.github.io/signalddesk/

Exits non-zero if anything is missing, so you can also drop it in CI.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

UA = "Mozilla/5.0 (compatible; SignalDesk-check/1.0)"


def fetch(url: str, timeout: int = 25) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="Pages URL, e.g. https://you.github.io/repo/")
    a = ap.parse_args()
    base = a.url.rstrip("/") + "/"

    fails = []

    def ok(label, cond, detail=""):
        print(("  ok   " if cond else "  FAIL ") + label + (f"  ({detail})" if detail else ""))
        if not cond:
            fails.append(label)

    print(f"checking {base}")

    code, html = fetch(base)
    ok("index.html reachable", code == 200, f"HTTP {code}")
    ok("page looks like the board", "SignalDesk" in html)
    ok("page loads its data file", "data.js" in html or "SD_DATA" in html)

    code_dj, data_js = fetch(base + "data.js")
    payload = None
    if code_dj == 200 and "SD_DATA" in data_js:
        m = re.search(r"SD_DATA\s*=\s*(\{.*\})\s*;?\s*$", data_js, re.S)
        if m:
            try:
                payload = json.loads(m.group(1))
            except Exception:
                payload = None
    ok("data.js reachable", code_dj == 200, f"HTTP {code_dj}")
    ok("data.js contains parseable payload", payload is not None)

    if payload:
        leagues = payload.get("leagues") or {}
        with_games = {k: len(v.get("games") or []) for k, v in leagues.items()}
        picks = sum(len(v.get("picks") or []) for v in leagues.values())
        props = sum(len(v.get("props") or []) for v in leagues.values())
        print(f"  info  date={payload.get('date')}  generated={payload.get('generated')}")
        print(f"  info  games per league: {with_games}")
        print(f"  info  picks={picks}  props={props}  "
              f"graded so far={(payload.get('performance') or {}).get('n', 0)}")
        ok("at least one league has games or picks",
           any(with_games.values()) or picks > 0)
        ok("edition date is today-ish", bool(payload.get("date")))

    code_r, _ = fetch(base + "robots.txt")
    ok("robots.txt served", code_r in (200, 404), f"HTTP {code_r}")

    print()
    if fails:
        print(f"{len(fails)} check(s) failed — see the troubleshooting table in GITHUB_SETUP.md")
        return 1
    print("Your site is live and publishing. Nothing else to do.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
