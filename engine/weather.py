"""Free weather for outdoor games (Open-Meteo, no key).

Wind and precipitation move football totals by several points, and a pure
numbers model that ignores them will happily "find" 9-point edges that are
really weather. We geocode the venue city once (cached forever) and pull the
hourly forecast for kickoff.
"""
from __future__ import annotations

import urllib.parse
from datetime import date, datetime, timezone

from . import config as C
from .util import get_json_soft, read_json, write_json

GEO = C.STATE / "geo_cache.json"
_MEMO = {"geo": None}

# NFL/NCAAF domes and covered stadiums — skip the lookup entirely.
DOME_VENUES = {
    "Mercedes-Benz Stadium", "Caesars Superdome", "Ford Field", "U.S. Bank Stadium",
    "Lucas Oil Stadium", "SoFi Stadium", "Allegiant Stadium", "State Farm Stadium",
    "AT&T Stadium", "NRG Stadium", "Lumen Field", "Alamodome", "BC Place Stadium",
}

WIND_PENALTY = [(25, -3.5), (18, -2.2), (13, -1.1), (9, -0.4)]
PRECIP_PENALTY = [(0.75, -2.0), (0.5, -1.2), (0.25, -0.5)]
COLD_PENALTY = [(-10, -1.6), (0, -1.0), (20, -0.4)]   # celsius thresholds


def _load_geo() -> dict:
    if _MEMO["geo"] is None:
        _MEMO["geo"] = read_json(GEO) or {}
    return _MEMO["geo"]


def geocode(city: str, region: str | None = None) -> tuple[float, float] | None:
    if not city:
        return None
    geo = _load_geo()
    key = f"{city}|{region or ''}".lower()
    if key in geo:
        v = geo[key]
        return (v[0], v[1]) if v else None
    q = urllib.parse.quote(city + (", " + region if region else ""))
    d = get_json_soft(
        f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=1&language=en&format=json",
        default=None, timeout=12)
    res = (d or {}).get("results") or []
    if not res:
        geo[key] = None
        write_json(GEO, geo)
        return None
    lat, lon = res[0]["latitude"], res[0]["longitude"]
    geo[key] = [lat, lon]
    write_json(GEO, geo)
    return lat, lon


def game_weather(venue: str, city: str, region: str | None,
                 kickoff_iso: str | None, indoor: bool = False) -> dict | None:
    """Return a small weather dict for an outdoor game, or None."""
    if indoor or (venue or "") in DOME_VENUES:
        return None
    coords = geocode(city, region)
    if not coords:
        return None
    lat, lon = coords
    d = get_json_soft(
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat:.3f}&longitude={lon:.3f}"
        "&hourly=temperature_2m,precipitation_probability,wind_speed_10m"
        "&forecast_days=4&timezone=UTC", default=None, timeout=15)
    if not d or "hourly" not in d:
        return None
    try:
        target = None
        if kickoff_iso:
            target = datetime.strptime(kickoff_iso, "%Y-%m-%dT%H:%MZ").replace(
                tzinfo=timezone.utc)
        times = d["hourly"]["time"]
        idx = 0
        if target:
            want = target.strftime("%Y-%m-%dT%H:00")
            if want in times:
                idx = times.index(want)
            else:
                # nearest hour
                idx = min(range(len(times)),
                          key=lambda i: abs((datetime.strptime(times[i], "%Y-%m-%dT%H:%M")
                                             .replace(tzinfo=timezone.utc) - target)
                                            .total_seconds()))
        temp = d["hourly"]["temperature_2m"][idx]
        precip = d["hourly"]["precipitation_probability"][idx] or 0
        wind = d["hourly"]["wind_speed_10m"][idx] or 0
    except Exception:
        return None

    adj = 0.0
    notes = []
    for thr, val in WIND_PENALTY:
        if wind >= thr:
            adj += val
            notes.append(f"wind {wind:.0f} km/h")
            break
    for thr, val in PRECIP_PENALTY:
        if precip >= thr * 100:
            adj += val
            notes.append(f"{precip:.0f}% precip")
            break
    for thr, val in COLD_PENALTY:
        if temp <= thr:
            adj += val
            notes.append(f"{temp:.0f}°C")
            break
    return dict(temp_c=round(temp, 1), wind_kmh=round(wind, 1),
                precip_pct=round(precip), total_adj=round(adj, 2),
                note=", ".join(notes) if notes else "clear")


def apply_weather(league: str, games: list[dict]) -> None:
    """Attach `weather` + a total adjustment to outdoor football games."""
    if league not in ("NFL", "NCAAF"):
        return
    for g in games:
        if g.get("neutral") is None:
            continue
        v = g.get("_venue_detail") or {}
        w = game_weather(g.get("venue"), v.get("city"), v.get("state"),
                         g.get("date"), indoor=bool(v.get("indoor")))
        if w:
            g["weather"] = w
