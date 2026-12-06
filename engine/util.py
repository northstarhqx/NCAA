"""Small helpers: HTTP with retry/cache, IO, odds math, dates."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config as C

_CACHE_DIR = C.DATA / "state" / "httpcache"
_CACHE_DIR.mkdir(parents=True, exist_ok=True)
_TTL = int(__import__("os").environ.get("HTTP_CACHE_TTL", "1800"))


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def _cache_path(url: str) -> Path:
    return _CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".json")


def get_json(url: str, retries: int = 3, timeout: int = 30, cache: bool = True):
    """GET JSON with on-disk cache, exponential backoff and gzip support."""
    cp = _cache_path(url)
    if cache and cp.exists() and (time.time() - cp.stat().st_mtime) < _TTL:
        try:
            return json.loads(cp.read_text())
        except Exception:
            pass

    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": C.USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                    "Accept-Encoding": "gzip",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            data = json.loads(raw.decode("utf-8", "replace"))
            if cache:
                try:
                    cp.write_text(json.dumps(data))
                except Exception:
                    pass
            return data
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"GET failed {url}: {last}")


def get_json_soft(url: str, default=None, **kw):
    try:
        return get_json(url, **kw)
    except Exception:
        return default


def core(url: str) -> str:
    """ESPN core refs come back as http://; upgrade for safety."""
    return url.replace("http://", "https://")


# --------------------------------------------------------------------------
# IO
# --------------------------------------------------------------------------
def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return default


def write_json(path: Path, obj, indent: int | None = None) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, separators=None if indent else (",", ":"), indent=indent,
                              default=str))
    tmp.replace(p)


# --------------------------------------------------------------------------
# Dates (everything internal is UTC; "slate" is the US game day)
# --------------------------------------------------------------------------
def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def iso(d) -> str:
    return d.strftime("%Y-%m-%d") if isinstance(d, date) else str(d)


def season_year(d: date, mapping: dict) -> int:
    if C.SEASON_YEAR_OVERRIDE:
        return int(C.SEASON_YEAR_OVERRIDE)
    # A season runs Jul 1 -> Jun 30 for the leagues here.
    return d.year if d.month >= 7 else d.year - 1


# --------------------------------------------------------------------------
# Odds math
# --------------------------------------------------------------------------
def american_to_decimal(a) -> float:
    try:
        a = float(a)
    except (TypeError, ValueError):
        return 1.0
    if a == 0:
        return 1.0
    return 1 + (a / 100.0 if a > 0 else 100.0 / abs(a))


def decimal_to_american(d: float) -> int:
    if d <= 1.0:
        return 0
    return int(round((d - 1) * 100)) if d >= 2.0 else int(round(-100 / (d - 1)))


def american_str(a) -> str:
    try:
        a = int(round(float(a)))
    except (TypeError, ValueError):
        return "—"
    return f"+{a}" if a > 0 else f"{a}"


def implied(american) -> float:
    a = float(american)
    return (-a) / (-a + 100.0) if a < 0 else 100.0 / (a + 100.0)


def devig(pairs: list[tuple[str, float]]) -> dict[str, float]:
    """pairs = [(outcome, american)] -> normalised probabilities (sum 1)."""
    raw = {k: max(min(implied(a), 0.999), 0.001) for k, a in pairs}
    s = sum(raw.values())
    return {k: v / s for k, v in raw.items()} if s > 0 else raw


def kelly(p: float, dec: float, fraction: float = 0.25) -> float:
    b = dec - 1.0
    if b <= 0:
        return 0.0
    f = (p * b - (1 - p)) / b
    return max(0.0, min(f * fraction, 0.02))


def norm_cdf(x: float, mu: float = 0.0, sd: float = 1.0) -> float:
    if sd <= 0:
        return 0.0 if x < mu else 1.0
    return 0.5 * (1.0 + math.erf((x - mu) / (sd * math.sqrt(2))))


def p_over(line: float, mu: float, sd: float) -> float:
    """P(X > line) for a continuous X; pushes are negligible/rounded here."""
    return 1.0 - norm_cdf(line, mu, sd)


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def fmt_pct(x: float, digits: int = 1) -> str:
    return f"{100 * x:.{digits}f}%"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    try:
        return datetime.strptime(s.replace("Z", "+0000"), "%Y-%m-%dT%H:%M%z")
    except Exception:
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return datetime.now(timezone.utc)


def us_game_date(event_date_iso: str) -> date:
    """ESPN kickoff times are UTC; the betting slate is US Eastern."""
    dt = parse_iso(event_date_iso).astimezone(timezone(timedelta(hours=-5)))
    return dt.date()
