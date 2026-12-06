"""Persistent recent-results digest.

Re-fetching 40 days of scoreboards every run is wasteful and slow. We keep a
rolling per-league digest in `data/state/recent_<LG>.json`, only fetching the
days we don't already have. The file is committed by the Action, so runs stay
cheap and the ratings are reproducible from the repo alone.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config as C
from .fetch import _scoreboard_url, _parse_event
from .util import get_json_soft, iso, read_json, write_json

DEFAULT_DAYS = {"NFL": 130, "NCAAF": 140, "NCAAB": 120, "NHL": 150}
_MEMO: dict[str, dict] = {}


def _path(league: str):
    return C.STATE / f"recent_{league}.json"


def load(league: str) -> dict:
    if league in _MEMO:
        return _MEMO[league]
    d = read_json(_path(league)) or {}
    d.setdefault("days", {})
    d.setdefault("league", league)
    d.setdefault("version", 1)
    _MEMO[league] = d
    return d


def save(league: str, d: dict) -> None:
    d["days"] = {k: v for k, v in sorted(d["days"].items())
                 if len(k) == 10 and k.count("-") == 2}
    write_json(_path(league), d)


def recent_results(league: str, days: int | None = None,
                   today: date | None = None, max_fetch: int = 150) -> list[dict]:
    """Completed games from the last `days` days, oldest first."""
    days = days or DEFAULT_DAYS.get(league, 60)
    today = today or date.today()
    d = load(league)
    lg = C.LEAGUES[league]
    cutoff = today - timedelta(days=days)

    have = {k for k in d["days"] if k >= iso(cutoff)}
    need = [cutoff + timedelta(days=i) for i in range(days + 1)] if False else []
    cur = cutoff
    while cur <= today and len(need) < max_fetch:
        if iso(cur) not in have:
            need.append(cur)
        cur += timedelta(days=1)

    changed = False
    for day in need:
        data = get_json_soft(_scoreboard_url(lg, day, None), default={"events": []})
        events = []
        for ev in (data or {}).get("events", []) or []:
            e = _parse_event(ev, league)
            if not e or not e.get("completed"):
                continue
            if e["home"].get("score") is None or e["away"].get("score") is None:
                continue
            events.append(dict(
                id=e["id"], date=e["date"], slate=e["slate"], neutral=e["neutral"],
                home=dict(id=e["home"]["id"], abbr=e["home"]["abbr"],
                          name=e["home"]["name"], score=e["home"]["score"]),
                away=dict(id=e["away"]["id"], abbr=e["away"]["abbr"],
                          name=e["away"]["name"], score=e["away"]["score"]),
            ))
        d["days"][iso(day)] = events
        changed = True

    # Drop anything older than the window (keep the file small).
    d["days"] = {k: v for k, v in d["days"].items() if k >= iso(cutoff)}
    if changed or True:
        save(league, d)

    out = [g for k, v in sorted(d["days"].items()) for g in v]
    return out


def form_map(league: str, days: int = 40, today: date | None = None) -> dict[str, dict]:
    """team_id -> recent scoring profile, from the cached digest."""
    games = recent_results(league, days=days, today=today)
    agg: dict[str, dict] = {}
    for g in games:
        for me, opp in (("home", "away"), ("away", "home")):
            t, o = g[me], g[opp]
            a = agg.setdefault(t["id"], dict(games=0, pf=0.0, pa=0.0, wins=0,
                                             margins=[], name=t.get("abbr")))
            a["games"] += 1
            a["pf"] += t["score"]
            a["pa"] += o["score"]
            a["wins"] += int(t["score"] > o["score"])
            a["margins"].append(t["score"] - o["score"])
    out = {}
    for tid, a in agg.items():
        g = a["games"]
        out[tid] = dict(
            games=g,
            ppg=round(a["pf"] / g, 1),
            papg=round(a["pa"] / g, 1),
            diff=round((a["pf"] - a["pa"]) / g, 1),
            winpct=round(a["wins"] / g, 3),
            last5=round(sum(a["margins"][-5:]) / min(5, g), 1),
        )
    return out
