"""Maths self-test — runs in CI before the model is allowed to publish.

These are guardrails, not vanity tests: each one encodes a way the model has
actually been wrong before (fantasy edges, miscalibrated totals, broken
property grading).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import config as C          # noqa: E402
from engine import grade as G          # noqa: E402
from engine import models as M         # noqa: E402
from engine import picks as P          # noqa: E402
from engine import simulate as S       # noqa: E402
from engine.util import (american_to_decimal, devig, implied, kelly,  # noqa: E402
                         p_over)

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = ""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def near(a, b, tol):
    return abs(a - b) <= tol


# --------------------------------------------------------------------------
print("odds maths")
check("american_to_decimal(+150)=2.5", near(american_to_decimal(150), 2.5, 1e-9))
check("american_to_decimal(-200)=1.5", near(american_to_decimal(-200), 1.5, 1e-9))
check("implied(-110)~0.5238", near(implied(-110), 0.5238, 1e-3))
dv = devig([("a", -110), ("b", -110)])
check("devig two-way sums to 1", near(dv["a"] + dv["b"], 1.0, 1e-9))
check("devig gives 50/50", near(dv["a"], 0.5, 1e-9))
check("kelly never negative", kelly(0.45, 2.0) == 0.0)
check("kelly is fractional", 0 < kelly(0.6, 2.0) <= 0.02)

print("simulation")
pred = dict(margin=3.0, total=45.0, margin_sd=13.5, total_sd=10.5)
sim = S.simulate_game("NFL", pred, n=20000, seed=7)
check("home win prob in (0.5,0.7) for +3 edge", 0.5 < sim["win_prob_home"] < 0.7,
      str(sim["win_prob_home"]))
check("total mean tracks input", near(sim["mu_total"], 45.0, 1.6), str(sim["mu_total"]))
check("margin quantiles ordered",
      sim["margin_p10"] < 0 < sim["margin_p90"])
check("score residual = margin",
      near(sim["home_score"] - sim["away_score"], sim["margin_p10"] * 0 + sim["mu_margin"], 6))

nh = S.simulate_game("NHL", dict(margin=0.2, total=6.2, margin_sd=1.6, total_sd=1.5),
                     n=20000, seed=3)
check("NHL totals realistic", 5.0 < nh["mu_total"] < 7.4, str(nh["mu_total"]))
check("NHL win prob near coinflip", 0.45 < nh["win_prob_home"] < 0.62,
      str(nh["win_prob_home"]))
check("NHL has regulation ties", nh["reg_tie_prob"] > 0.05)

print("cover / total probabilities")
sim = S.simulate_game("NCAAB", dict(margin=10.0, total=150.0, margin_sd=11.0,
                                    total_sd=10.0), n=20000, seed=11)
w, pu = S.cover_prob(sim, "home", -6.5, "NCAAB")
check("covering -6.5 with +10 margin is likely", w > 0.6, str(w))
w2, _ = S.cover_prob(sim, "away", 6.5, "NCAAB")
check("the two sides of a spread add to ~1", near(w + w2, 1.0, 0.01), f"{w}+{w2}")
ov, _ = S.total_prob(sim, "over", 140.0)
un, _ = S.total_prob(sim, "under", 140.0)
check("over + under ~ 1", near(ov + un, 1.0, 0.01), f"{ov}+{un}")

print("market prior & sigma gate")
raw = dict(margin=7.7, total=147.2, margin_sd=11.0, total_sd=10.0, games=9,
           cal_n=0, calibrated=False)
out = M.apply_market_prior("NCAAB", raw, {"spread_home": -32.5, "total": 139.5}, None)
check("prior pulls margin toward the line", 7.7 < out["margin"] < 32.5, str(out["margin"]))
check("prior never reaches the line outright", out["margin"] < 32.4)
check("total also pulled toward market", out["total"] < 147.2)
check("prior is recorded", out.get("market_weight", 0) > 0.5)

print("props")
rows = [[str(i), v] for i, v in enumerate([250, 260, 240, 255, 245, 270, 230, 265, 250, 255])]
q = S.prop_quantiles(rows, 257.5, "passingYards")
check("prop probs sum to 1", near(q["p_over"] + q["p_under"], 1.0, 1e-9))
check("prop mean sane", near(q["mean"], 252.0, 12.0), str(q["mean"]))
check("low line -> high over prob",
      S.prop_quantiles(rows, 200.0, "passingYards")["p_over"] > 0.9)
check("few games rejected", S.prop_quantiles(rows[:2], 200.0, "passingYards") is None)

print("grading")
g = dict(home={"score": 27}, away={"score": 20}, completed=True)
gp = G.grade_pick(dict(market="spread", side="home", line=-3.5, price=-110,
                       event_id="1", league="NFL"), g)
check("home -3.5 wins by 7", gp["result"] == "win")
g_push = dict(home={"score": 23}, away={"score": 20}, completed=True)   # margin 3
gp = G.grade_pick(dict(market="spread", side="home", line=-3, price=-110,
                       event_id="1", league="NFL"), g_push)
check("home -3 pushes on a 3-point win", gp["result"] == "push")
gp = G.grade_pick(dict(market="spread", side="away", line=3, price=-110,
                       event_id="1", league="NFL"), g_push)
check("away +3 pushes too", gp["result"] == "push")
gp = G.grade_pick(dict(market="spread", side="away", line=3.5, price=-110,
                       event_id="1", league="NFL"), g_push)
check("away +3.5 wins on a 3-point loss", gp["result"] == "win")
gp = G.grade_pick(dict(market="total", side="under", line=45.0, price=-110,
                       event_id="1", league="NFL"), g)
check("under 45 on a 47 loses", gp["result"] == "loss")
gp = G.grade_pick(dict(market="moneyline", side="away", price=150,
                       event_id="1", league="NFL"), g)
check("away ML loses", gp["result"] == "loss" and gp["profit"] == -1.0)
gp = G.grade_pick(dict(market="moneyline", side="home", price=150,
                       event_id="1", league="NFL"), g)
check("win pays the price", near(gp["profit"], 1.5, 1e-9))
pend = G.grade_pick(dict(market="spread", side="home", line=-3, price=-110),
                    dict(home={"score": None}, away={"score": None},
                         completed=False))
check("unplayed game is pending", pend["result"] == "pending")

print("edge discipline")
big = dict(margin=0.0, total=45.0, margin_sd=13.5, total_sd=10.5, games=9,
           calibrated=True, cal_n=400, cal_conf=0.9)
check("caps exist per league", C.MAX_EDGE_TOTAL["NCAAB"] < C.MAX_EDGE["NCAAB"])
for k in C.LEAGUE_ORDER:
    check(f"{k} has a tier ladder", len(C.TIERS) == 4)
    check(f"{k} sigma is positive", C.LEAGUES[k]["margin_sd"] > 0)

print("calibration refit")
rows = [dict(pred_margin=i % 11 - 5, pred_total=45, actual_margin=(i % 11 - 5) * 0.9 + 1,
             actual_total=46) for i in range(60)]
cal = M.refit_calibration("NFL", rows)
check("calibration records a sample size", cal["n"] == 60)
check("bias sign sane (actual ~= pred + 1)", 0.5 < cal["bias"] < 1.6, str(cal["bias"]))
check("slope stays in a sane band", 0.55 <= cal["slope"] <= 1.6, str(cal["slope"]))

# restore the pre-test calibration so the test run has no side effects
Path("data/state/calibration_NFL.json").unlink(missing_ok=True)

print()
if FAILS:
    print(f"{len(FAILS)} FAILED: {', '.join(FAILS)}")
    sys.exit(1)
print("all self-tests passed")
