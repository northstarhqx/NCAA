"""Grading: score every past pick against the actual result, then feed the
outcome back into the ratings and the calibration layer.

Pick schema additions when graded:
    result: win | loss | push | void
    actual: {home_score, away_score, total, margin}
    profit: units (stake = 1u, American price)
"""
from __future__ import annotations

from datetime import date

from . import config as C
from . import models as M
from .util import american_to_decimal, read_json, write_json, clamp

PICKFILE = lambda d: C.PICKS / f"{d}.json"        # noqa: E731
GRADEFILE = lambda d: C.HIST / f"{d}.json"        # noqa: E731


def grade_pick(pick: dict, game: dict) -> dict:
    """Attach result + profit to one pick (does not mutate the input)."""
    hp, ap = game["home"].get("score"), game["away"].get("score")
    p = dict(pick)
    if hp is None or ap is None or not game.get("completed"):
        p["result"] = "pending"
        return p
    margin = hp - ap
    total = hp + ap
    p["actual"] = dict(home_score=hp, away_score=ap, margin=margin, total=total)

    mkt, side, line = pick["market"], pick["side"], pick.get("line")
    dec = american_to_decimal(pick.get("price", -110))
    if mkt == "moneyline":
        win = (side == "home" and margin > 0) or (side == "away" and margin < 0)
        res = "win" if win else ("push" if margin == 0 else "loss")
    elif mkt == "spread":
        adj = (margin + line) if side == "home" else (-margin + line)
        res = "win" if adj > 0 else ("push" if adj == 0 else "loss")
    elif mkt == "total":
        adj = (total - line) if side == "over" else (line - total)
        res = "win" if adj > 0 else ("push" if adj == 0 else "loss")
    elif mkt == "prop":
        res = grade_prop(pick, game, league=pick.get("league"))
    else:
        res = "void"

    p["result"] = res
    p["profit"] = 0.0 if res in ("push", "void", "pending") else (
        round(dec - 1, 4) if res == "win" else -1.0)
    return p


def grade_prop(pick: dict, game: dict | None = None, league: str | None = None) -> str:
    """Props grade from the player's game log, keyed by the ESPN event id.

    We only look at the log *after* the game is final, and we match on the
    event id, so a statline from another game can never leak in.
    """
    from . import fetch as F
    league = league or pick.get("league")
    if not league:
        return "pending"
    aid = pick.get("player_id") or pick.get("athlete_id")
    if not aid:
        return "pending"
    log = F.fetch_player_log(league, aid)   # uncached: we want the new game
    rows = (log.get("by_stat") or {}).get(pick["stat"]) or []
    val = None
    for eid, v in rows:
        if str(eid) == str(pick["event_id"]):
            val = v
            break
    if val is None:
        return "pending"
    line = pick["line"]
    if abs(val - line) < 1e-9:
        return "push"
    over = val > line
    won = (over and pick["side"] == "over") or ((not over) and pick["side"] == "under")
    return "win" if won else "loss"


# --------------------------------------------------------------------------
def record_day(day: date, results: list[dict], picks_by_date: dict[str, list[dict]]) -> dict:
    """Write data/history/<date>.json: final scores + graded picks."""
    payload = dict(
        date=day.isoformat(),
        graded_at=date.today().isoformat(),
        games=[dict(id=g["id"], league=g["league"], name=g.get("short_name"),
                    home=g["home"].get("short"), away_team=g["away"].get("short"),
                    home_score=g["home"].get("score"), away_score=g["away"].get("score"),
                    status=g.get("status"))
               for g in results],
        picks=picks_by_date.get(day.isoformat(), []),
    )
    write_json(GRADEFILE(day), payload)
    return payload


def load_all_history() -> list[dict]:
    out = []
    for f in sorted(C.HIST.glob("*.json")):
        d = read_json(f)
        if isinstance(d, dict):
            out.append(d)
    return out


def summary(history: list[dict]) -> dict:
    """Aggregate performance across everything graded so far."""
    rows = []
    for day in history:
        for p in day.get("picks") or []:
            if p.get("result") in ("win", "loss", "push"):
                rows.append(p)
    if not rows:
        return dict(n=0, wins=0, losses=0, pushes=0, units=0.0, roi=0.0,
                    hit_rate=0.0, by_tier={}, by_league={}, by_market={},
                    by_day=[], streak=None, clv=None)
    wins = sum(1 for r in rows if r["result"] == "win")
    losses = sum(1 for r in rows if r["result"] == "loss")
    pushes = sum(1 for r in rows if r["result"] == "push")
    units = sum(r.get("profit") or 0 for r in rows)
    n = wins + losses + pushes
    hit = wins / max(1, wins + losses)

    def agg(key):
        out = {}
        for r in rows:
            k = r.get(key) or "?"
            a = out.setdefault(k, dict(n=0, w=0, l=0, p=0, units=0.0))
            a["n"] += 1
            a[r["result"][0] if r["result"] != "push" else "p"] += 1
            a["units"] += r.get("profit") or 0
        for k, a in out.items():
            decided = a["w"] + a["l"]
            a["hit_rate"] = round(a["w"] / decided, 4) if decided else None
            a["roi"] = round(a["units"] / max(1, a["n"]), 4)
            a["units"] = round(a["units"], 2)
        return out

    by_day = []
    for day in history:
        d = [p for p in day.get("picks") or []
             if p.get("result") in ("win", "loss", "push")]
        if not d:
            continue
        w = sum(1 for p in d if p["result"] == "win")
        l = sum(1 for p in d if p["result"] == "loss")
        u = sum(p.get("profit") or 0 for p in d)
        by_day.append(dict(date=day["date"], n=len(d), wins=w, losses=l,
                           units=round(u, 2), hit_rate=round(w / max(1, w + l), 4)))

    streak = None
    for r in sorted(rows, key=lambda x: (x.get("slate") or "", x.get("event_id") or ""),
                    reverse=True):
        if r["result"] == "push":
            continue
        if streak is None:
            streak = dict(type=r["result"], length=1)
        elif streak["type"] == r["result"]:
            streak["length"] += 1
        else:
            break

    return dict(
        n=n, wins=wins, losses=losses, pushes=pushes,
        win_rate=round(wins / max(1, n), 4),
        hit_rate=round(hit, 4),
        units=round(units, 2), roi=round(units / max(1, n), 4),
        by_tier=agg("tier"), by_league=agg("league"), by_market=agg("market"),
        by_day=sorted(by_day, key=lambda x: x["date"]), streak=streak,
        first=rows[0].get("slate") if rows else None,
    )


def model_grading_rows(picks: list[dict], games_by_id: dict[str, dict]) -> list[dict]:
    """Rows for the calibration fit: predicted vs actual, per *game*."""
    rows = []
    seen = set()
    for p in picks:
        eid = p.get("event_id")
        if eid in seen or p.get("market") not in ("spread", "total"):
            continue
        g = games_by_id.get(eid)
        if not g or not g.get("completed"):
            continue
        hp, ap = g["home"].get("score"), g["away"].get("score")
        if hp is None or ap is None:
            continue
        seen.add(eid)
        rows.append(dict(pred_margin=p.get("model_margin"),
                         pred_total=p.get("model_total"),
                         actual_margin=hp - ap, actual_total=hp + ap))
    return rows
