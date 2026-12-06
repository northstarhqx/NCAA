"""Player prop modelling.

For each priced prop we pull the player's game log (cached 12h), keep only
games *before* today (no lookahead), apply a small home/away venue factor,
and turn the distribution into P(over). ESPN publishes the line and price
target but not the juice, so we price at a flat -115 and let a confidence
score + Kelly sizing communicate risk.
"""
from __future__ import annotations

from . import config as C
from . import fetch as F
from . import simulate as S
from .util import clamp

MAX_PLAYERS_PER_EVENT = 14

# Which stats matter per league (keeps the API bill small and the board sharp).
LEAGUE_STATS = {
    "NFL": {"passingYards", "passingTouchdowns", "rushingYards", "receivingYards",
            "receptions", "completions"},
    "NCAAF": {"passingYards", "rushingYards", "receivingYards", "receptions",
              "passingTouchdowns"},
    "NCAAB": {"points", "rebounds", "assists", "pointsRebounds"},
    "NHL": {"shotsOnGoal", "goals", "saves", "points"},
}

VENUE_FACTOR = {
    # Tiny, empirical-ish nudges; kept small on purpose.
    ("NCAAB", "home"): 1.015, ("NCAAB", "away"): 0.99,
    ("NFL", "home"): 1.005, ("NFL", "away"): 0.995,
    ("NHL", "home"): 1.005, ("NHL", "away"): 0.995,
}


def props_for_league(league: str, games: list[dict], limit_events: int = 6) -> list[dict]:
    """Fetch props for the most interesting upcoming games and model them."""
    allowed = LEAGUE_STATS[league]
    upcoming = [g for g in games if g.get("status") == "STATUS_SCHEDULED"][:limit_events]
    out: list[dict] = []
    seen_keys: set[tuple] = set()
    for g in upcoming:
        try:
            raw = F.fetch_props(league, g)
        except Exception:
            raw = []
        if not raw:
            continue
        # Keep the most "marketable" lines: primary stats, sensible thresholds.
        raw = [r for r in raw if r["stat"] in allowed]
        raw.sort(key=lambda r: (_stat_rank(r["stat"]), r["player"]))
        per_player: dict[str, int] = {}
        kept = []
        for r in raw:
            c = per_player.get(r["athlete_id"], 0)
            if c >= 2:
                continue
            per_player[r["athlete_id"]] = c + 1
            kept.append(r)
            if len(kept) >= MAX_PLAYERS_PER_EVENT * 3:
                break

        # Model each kept prop.
        for r in kept:
            side_of_team = None
            if r.get("team_id") == g["home"]["id"]:
                side_of_team = "home"
            elif r.get("team_id") == g["away"]["id"]:
                side_of_team = "away"
            vf = VENUE_FACTOR.get((league, side_of_team or "home"), 1.0)
            log = F.player_log_cached(league, r["athlete_id"])
            rows = (log.get("by_stat") or {}).get(r["stat"]) or []
            # strip obviously-empty rows
            rows = [[e, v] for e, v in rows if v is not None]
            q = S.prop_quantiles(rows, r["line"], r["stat"], venue_factor=vf)
            if not q:
                continue
            key = (r["athlete_id"], r["stat"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            r2 = dict(r)
            r2.update(q)
            r2["matchup"] = g["short_name"]
            r2["date"] = g.get("date")
            r2["slate"] = g.get("slate")
            out.append(r2)
    # Best few only.
    out.sort(key=lambda x: -abs((x["p_over"] or 0.5) - 0.5))
    return out


def _stat_rank(stat: str) -> int:
    order = ["points", "passingYards", "rushingYards", "receivingYards", "rebounds",
             "assists", "shotsOnGoal", "goals", "saves", "pointsRebounds",
             "receptions", "completions", "passingTouchdowns"]
    return order.index(stat) if stat in order else 99
