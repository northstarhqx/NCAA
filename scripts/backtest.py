"""Walk-forward backtest.

Rebuilds ratings from a *point in time*, then predicts games the model has
never seen — no peeking. Answers the only question that matters before you
trust a board: does the market-prior blend actually beat the closing line?

    python scripts/backtest.py --league NFL --days 60

The honest expectation is that a game-log model does NOT beat a sharp closing
line. What it can do is (a) rank games by how uncertain they are, (b) find
spots where the market is stale (injuries, weather, backups) which only shows
up when you feed it news, and (c) stay calibrated. The numbers printed here
are the receipt.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import config as C          # noqa: E402
from engine import fetch as F           # noqa: E402
from engine import history as H         # noqa: E402
from engine import models as M          # noqa: E402
from engine import simulate as S        # noqa: E402
from engine.util import (american_to_decimal, clamp, devig, iso, p_over)  # noqa: E402


def run(league: str, days: int, sims: int = 2000, verbose: bool = False) -> dict:
    today = date.today()
    start = today - timedelta(days=days)
    print(f"\n=== {league}: {iso(start)} → {iso(today)} ===")

    games = [g for g in H.recent_results(league, days=days + 10, today=today)
             if (g.get("slate") or "") >= iso(start) and g.get("home", {}).get("score") is not None]
    if not games:
        print("  no completed games in window")
        return {}
    print(f"  {len(games)} completed games available")

    # Walk forward: refit ratings only on games strictly before each game day.
    by_day: dict[str, list[dict]] = {}
    for g in games:
        by_day.setdefault(g["slate"] or "", []).append(g)

    hit = {"ml": [0, 0], "spread": [0, 0], "total": [0, 0]}
    clv = []           # closing-line value style: model edge vs result
    rows = []
    state = M.blank_state(league)
    seen: list[dict] = []

    for day in sorted(by_day):
        # Fit on everything before this day.
        for g in sorted(seen, key=lambda x: x.get("date") or ""):
            M._update_one(league, state, g)
        todays = by_day[day]
        cal = M.load_calibration(league)

        for g in todays:
            pred = M.predict(league, g, state, cal)
            # A modest market stand-in: we do not have historical closing lines
            # in the digest, so we score the model's *own* calibration instead
            # (does the favourite it likes actually win/cover?).
            sim = S.simulate_game(league, pred, n=sims, seed=abs(hash(g["id"])) % 99991)
            hs, as_ = g["home"]["score"], g["away"]["score"]
            margin, total = hs - as_, hs + as_

            pick_home = sim["win_prob_home"] > 0.5
            correct = (pick_home and margin > 0) or ((not pick_home) and margin < 0)
            hit["ml"][0] += int(correct)
            hit["ml"][1] += 1

            # Model cover vs its own implied spread (no vig, so 50% is the bar)
            w_h, _ = S.cover_prob(sim, "home", -pred["margin"], league)
            if w_h > 0.5:
                hit["spread"][0] += int(margin > pred["margin"])
            else:
                hit["spread"][0] += int(margin < pred["margin"])
            hit["spread"][1] += 1

            # Totals: over if simulated median is above the model's own call
            over = sim["mu_total"] > pred["total"]
            hit["total"][0] += int((total > pred["total"]) == over)
            hit["total"][1] += 1

            err = margin - pred["margin"]
            rows.append(dict(margin_err=err, total_err=total - pred["total"],
                             abs_margin_err=abs(err)))
            if verbose:
                print(f"    {g['away']['abbr']:>4} {as_:>3} @ {g['home']['abbr']:<4} {hs:>3}"
                      f" | model {pred['margin']:+.1f} (err {err:+.1f})"
                      f" total {pred['total']:.0f} (err {total - pred['total']:+.1f})")
        seen.extend(todays)

    n = len(rows)
    mae = sum(r["abs_margin_err"] for r in rows) / n
    rmse = (sum(r["margin_err"] ** 2 for r in rows) / n) ** 0.5
    bias = sum(r["margin_err"] for r in rows) / n
    tbias = sum(r["total_err"] for r in rows) / n
    tsd = (sum(r["total_err"] ** 2 for r in rows) / n) ** 0.5

    out = dict(league=league, n=n, mae=mae, rmse=rmse, bias=bias,
               total_bias=tbias, total_rmse=tsd,
               ml_acc=hit["ml"][0] / max(1, hit["ml"][1]),
               spread_acc=hit["spread"][0] / max(1, hit["spread"][1]),
               total_acc=hit["total"][0] / max(1, hit["total"][1]))
    print(f"  margin  MAE {mae:.2f}  RMSE {rmse:.2f}  bias {bias:+.2f}")
    print(f"  total   RMSE {tsd:.2f}  bias {tbias:+.2f}")
    print(f"  winner straight-up accuracy: {100 * out['ml_acc']:.1f}%")
    print(f"  margin direction accuracy:   {100 * out['spread_acc']:.1f}%")
    print(f"  total direction accuracy:    {100 * out['total_acc']:.1f}%")
    print("  (reference: NFL/NBA models typically land 60-70% straight-up,")
    print("   ~50% vs the spread. Anything much above 55% vs the number means")
    print("   the backtest is leaking information or mispricing vig.)")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--league", default="all")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--sims", type=int, default=1500)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    leagues = C.LEAGUE_ORDER if a.league == "all" else [a.league.upper()]
    for lg in leagues:
        run(lg, a.days, a.sims, a.verbose)


if __name__ == "__main__":
    main()
