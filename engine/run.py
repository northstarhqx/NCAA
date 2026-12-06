"""The daily pipeline.

    python -m engine.run            # today's slate + grade yesterday
    python -m engine.run --date 2026-12-06
    python -m engine.run --no-props --sims 8000

Steps
 0. grade yesterday from the history digest, refit calibration
 1. refresh the recent-results digest (shared, incremental)
 2. update Elo / point ratings with any newly finished games
 3. pull today's slate (incl. ESPN odds; core API fills college/NHL)
 4. simulate every game, attach form + injuries
 5. blend model vs market -> tiered picks + player props
 6. optional hybrid AI briefing per league
 7. write data/picks/<date>.json  (+ data/state/season_meta.json)
 8. rebuild the static site payload (web/data.json) and the index pages
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta

from . import ai as AI
from . import config as C
from . import fetch as F
from . import grade as G
from . import history as H
from . import models as M
from . import picks as P
from . import props as PR
from . import simulate as S
from .util import iso, now_iso, read_json, write_json


# --------------------------------------------------------------------------
def refresh_ratings(today: date) -> dict[str, dict]:
    out = {}
    for lg in C.LEAGUE_ORDER:
        try:
            finals = H.recent_results(lg, today=today)
            state = M.update_with_games(lg, finals)
            out[lg] = state
            print(f"  ratings {lg}: {len(finals)} games, {len(state['elo'])} teams")
        except Exception as e:  # noqa: BLE001
            print(f"  !! ratings {lg}: {e}")
            out[lg] = M.load_state(lg)
    return out


def grade_pending(today: date) -> int:
    """Grade any past pick file whose games are now final."""
    graded = 0
    for f in sorted(C.PICKS.glob("*.json"))[-14:]:
        d = read_json(f) or {}
        day = d.get("date")
        if not day or day >= iso(today):
            continue
        changed = False
        for lg in C.LEAGUE_ORDER:
            block = (d.get("leagues") or {}).get(lg)
            if not block:
                continue
            finals = {g["id"]: g for g in H.recent_results(lg, today=today)
                      if (g.get("slate") or "") == day}
            # Write the final scores back into the pick file so the site can
            # show results and the calibration layer has real outcome rows.
            for grow in block.get("games") or []:
                fg = finals.get(grow["id"])
                if fg:
                    grow["home"]["score"] = fg["home"].get("score")
                    grow["away"]["score"] = fg["away"].get("score")
                    grow["status"] = "STATUS_FINAL"
                    grow["model_pick"] = grow.get("model")
            if not finals:
                continue
            for pick in block.get("picks", []) + block.get("props", []):
                if pick.get("result") in ("win", "loss", "push", "void"):
                    continue
                g = finals.get(pick["event_id"])
                if not g:
                    continue
                g2 = dict(g, completed=True)
                pick2 = G.grade_pick(pick, g2)
                pick.clear()
                pick.update(pick2)
                changed = True
                if pick.get("result") != "pending":
                    graded += 1
        if changed:
            d["graded_at"] = now_iso()
            write_json(f, d)
            _write_history_day(day, d)

    # Refit the learning layer from everything graded so far.
    for lg in C.LEAGUE_ORDER:
        rows = _calibration_rows(lg)
        if rows:
            cal = M.refit_calibration(lg, rows)
            print(f"  calibration {lg}: n={cal.get('n')} bias={cal.get('bias')} "
                  f"slope={cal.get('slope')}")
    return graded


def _calibration_rows(league: str) -> list[dict]:
    rows = []
    for f in sorted(C.PICKS.glob("*.json"))[-60:]:
        d = read_json(f) or {}
        block = (d.get("leagues") or {}).get(league) or {}
        for g in block.get("games") or []:
            if g.get("status") not in ("STATUS_FINAL",):
                continue
            hs = g.get("home", {}).get("score")
            as_ = g.get("away", {}).get("score")
            if hs is None or as_ is None:
                continue
            m = g.get("model") or {}
            pm = m.get("margin_raw", m.get("margin"))
            pt = m.get("total_raw", m.get("total"))
            if pm is None:
                continue
            rows.append(dict(pred_margin=pm, pred_total=pt,
                             actual_margin=hs - as_, actual_total=hs + as_))
    return rows


def _write_history_day(day: str, payload: dict):
    picks = [p for lg in (payload.get("leagues") or {}).values()
             for p in (lg.get("picks") or []) + (lg.get("props") or [])]
    games = [dict(id=g["id"], league=lgk, name=g.get("matchup"),
                  home_score=(g.get("home") or {}).get("score"),
                  away_score=(g.get("away") or {}).get("score"),
                  status=g.get("status"))
             for lgk, lg in (payload.get("leagues") or {}).items()
             for g in lg.get("games") or []]
    write_json(C.HIST / f"{day}.json",
               dict(date=day, graded_at=now_iso(), picks=picks, games=games))


# --------------------------------------------------------------------------
def build_day(today: date, sims: int = C.SIMS_DEFAULT, do_props: bool = True,
              do_ai: bool = True) -> dict:
    print(f"[1/6] ratings")
    refresh_ratings(today)

    print(f"[2/6] slates")
    payload = dict(
        date=iso(today), generated=now_iso(), sims=sims,
        leagues={}, ai=None, providers=None,
    )
    for lg in C.LEAGUE_ORDER:
        try:
            games = F.fetch_scoreboard(lg, today)
        except Exception as e:  # noqa: BLE001
            print(f"  !! {lg} slate: {e}")
            games = []
        # Today's board can be empty on a non-game day; fall back to tomorrow.
        if not games:
            try:
                games = F.fetch_scoreboard(lg, today + timedelta(days=1))
                for g in games:
                    g["slate"] = iso(today + timedelta(days=1))
            except Exception:
                games = []
        print(f"  {lg}: {len(games)} games")

        ratings = M.load_state(lg)
        cal = M.load_calibration(lg)
        try:
            from . import weather as W
            W.apply_weather(lg, games)
        except Exception as e:  # noqa: BLE001
            print(f"    weather {lg}: {e}")
        preds, sims_map = {}, {}
        for g in games:
            pred = M.predict(lg, g, ratings, cal)
            # Weather nudge (outdoor football only).
            w = g.get("weather") or {}
            if w.get("total_adj"):
                pred["total_raw"] = pred["total"]
                pred["total"] = max(3.0, pred["total"] + w["total_adj"])
            # Market prior: the line is information, not the enemy.
            mp = None
            try:
                mk = _market_p(g.get("odds"))
                mp = mk
            except Exception:
                mp = None
            pred = M.apply_market_prior(lg, pred, g.get("odds"), mp)
            preds[g["id"]] = pred
            sim = S.simulate_game(lg, pred, n=sims, seed=_seed(g["id"]))
            sims_map[g["id"]] = sim
        # Persist the model's own call into the game row for later calibration.
        prop_rows = []
        if do_props and games:
            try:
                prop_rows = PR.props_for_league(lg, games)
            except Exception as e:  # noqa: BLE001
                print(f"    props {lg}: {e}")

        block = P.build_picks(lg, games, preds, sims_map, prop_rows, ratings)
        for row in block["games"]:
            pr = preds.get(row["id"]) or {}
            row["model"]["margin"] = round(pr.get("margin", 0), 2)
            row["model"]["total"] = round(pr.get("total", 0), 2)
            row["model"]["margin_raw"] = round(pr.get("model_margin_raw",
                                                      pr.get("margin", 0)), 2)
            row["model"]["total_raw"] = round(pr.get("model_total_raw",
                                                     pr.get("total", 0)), 2)
            row["model"]["market_weight"] = pr.get("market_weight")
            if row.get("weather") is not None:
                pass
            w = None
            for gg in games:
                if gg["id"] == row["id"]:
                    w = gg.get("weather")
                    break
            if w:
                row["weather"] = w
            row["home"]["score"] = row["home"].get("score")
            row["away"]["score"] = row["away"].get("score")
        block["news"] = F.fetch_news(lg, 8)
        block["injuries"] = _injuries_top(lg, games)
        payload["leagues"][lg] = block

    print(f"[3/6] AI research")
    providers = AI.providers() if do_ai else dict(mode="off")
    payload["providers"] = providers
    for lg in C.LEAGUE_ORDER:
        blk = payload["leagues"].get(lg)
        if not blk:
            continue
        if do_ai:
            try:
                blk["brief"] = AI.league_brief(
                    lg, blk["games"], blk["picks"], blk["props"],
                    blk.get("injuries"), blk.get("news"))
            except Exception as e:  # noqa: BLE001
                blk["brief"] = dict(league=lg, source="error", text=str(e))
        else:
            blk["brief"] = dict(league=lg, source="off", text="AI layer disabled.")

    # Save
    payload["summary"] = _day_summary(payload)
    write_json(C.PICKS / f"{iso(today)}.json", payload)
    print(f"[4/6] wrote data/picks/{iso(today)}.json")
    return payload


def _injuries_top(league: str, games: list[dict]) -> dict:
    if league not in ("NFL", "NHL"):
        return {}
    try:
        inj = F.fetch_injuries(league)
    except Exception:
        return {}
    ids = set()
    for g in games[:12]:
        ids.add(g["home"]["id"])
        ids.add(g["away"]["id"])
    return {k: v for k, v in inj.items() if k in ids}


def _market_p(odds: dict | None):
    from .util import devig
    if not odds:
        return None
    a, h = odds.get("ml_away"), odds.get("ml_home")
    if a is None or h is None:
        return None
    return devig([("away", a), ("home", h)]).get("home")


def _seed(event_id: str) -> int:
    try:
        return int(event_id) % (2 ** 31)
    except ValueError:
        return abs(hash(event_id)) % (2 ** 31)


def _day_summary(payload: dict) -> dict:
    picks = [p for b in payload["leagues"].values() for p in b["picks"]]
    props = [p for b in payload["leagues"].values() for p in b["props"]]
    games = [g for b in payload["leagues"].values() for g in b["games"]]
    tiers = {}
    for p in picks:
        tiers[p["tier"]] = tiers.get(p["tier"], 0) + 1
    return dict(games=len(games), picks=len(picks), props=len(props),
                tiers=tiers,
                best_edge=max([p["edge"] for p in picks], default=0),
                leagues={lg: dict(games=len(b["games"]), picks=len(b["picks"]),
                                  props=len(b["props"]))
                         for lg, b in payload["leagues"].items()})


# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SignalDesk daily pipeline")
    ap.add_argument("--date", default=None, help="slate date (YYYY-MM-DD)")
    ap.add_argument("--sims", type=int, default=C.SIMS_DEFAULT)
    ap.add_argument("--no-props", action="store_true")
    ap.add_argument("--no-ai", action="store_true")
    args = ap.parse_args(argv)

    today = (date.fromisoformat(args.date) if args.date else date.today())
    print(f"=== SignalDesk {iso(today)} ({args.sims} sims/game) ===")

    n = grade_pending(today)
    print(f"[0/6] graded {n} past picks")

    payload = build_day(today, args.sims, do_props=not args.no_props,
                        do_ai=not args.no_ai)

    # Rebuild site payload + season meta.
    from .report import build_site
    build_site()
    print("=== done ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
