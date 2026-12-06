"""Ratings and self-calibration.

Two independent team-strength estimates are blended:

1. **Elo** — classic, with a margin-of-victory multiplier and home-field
   handling. It is available from the first game of the season.
2. **Recency-weighted point ratings** — exponentially weighted average of
   points scored / allowed relative to the league average. It captures
   scoring level and pace better than Elo, but needs a few games.

The blend weight on (2) grows with games played, so early season leans on
Elo and mid-season leans on form. A cached *calibration* layer then corrects
systematic bias (e.g. the model chronically overrating home teams), refit
from the graded history every run. That is the "learns over time" loop.
"""
from __future__ import annotations

import math
from datetime import date

from . import config as C
from .util import clamp, read_json, write_json

ALPHA = 0.22  # EMA weight for the newest game


def _state_path(league: str):
    return C.STATE / f"ratings_{league}.json"


def _cal_path(league: str):
    return C.STATE / f"calibration_{league}.json"


def blank_state(league: str) -> dict:
    return dict(
        league=league,
        elo={},
        off={},      # points above league average scored
        deff={},     # points below league average allowed  (higher = better D)
        games={},
        league_avg=None,
        total_n=0,
        updated=None,
        last_event=None,
    )


def load_state(league: str) -> dict:
    s = read_json(_state_path(league)) or blank_state(league)
    for k, v in blank_state(league).items():
        s.setdefault(k, v)
    if not isinstance(s.get("last_event"), list):
        s["last_event"] = []
    return s


def save_state(league: str, s: dict) -> None:
    write_json(_state_path(league), s)


def load_calibration(league: str) -> dict:
    return read_json(_cal_path(league)) or dict(league=league, n=0, bias=0.0,
                                                slope=1.0, margin_sd=None,
                                                total_sd=None)


# --------------------------------------------------------------------------
# Rating updates
# --------------------------------------------------------------------------
def _regress(league: str, s: dict) -> None:
    """Shrink ratings toward the mean at the start of a season."""
    r0 = C.ELO_START[league]
    f = C.ELO_REGRESS[league] / 10.0  # applied per update is too strong; see below
    del f


def update_with_games(league: str, finals: list[dict], verbose: bool = False) -> dict:
    """Ingest completed games (oldest first) and update the rating state."""
    s = load_state(league)
    for g in sorted(finals, key=lambda x: x.get("date") or ""):
        if g["id"] in (s.get("last_event") or []):
            continue
        _update_one(league, s, g)
        s.setdefault("last_event", []).append(g["id"])
    s["last_event"] = (s.get("last_event") or [])[-4000:]
    s["updated"] = date.today().isoformat()
    save_state(league, s)
    return s


def _update_one(league: str, s: dict, g: dict) -> None:
    h, a = g["home"], g["away"]
    hs, as_ = h.get("score"), a.get("score")
    if hs is None or as_ is None:
        return
    hid, aid = h["id"], a["id"]
    r0 = C.ELO_START[league]
    eh = s["elo"].get(hid, r0)
    ea = s["elo"].get(aid, r0)
    hfa = 0.0 if g.get("neutral") else C.LEAGUES[league]["hfa"] * 25.0  # Elo points

    exp_h = 1.0 / (1.0 + 10 ** (-((eh + hfa) - ea) / 400.0))
    winner_h = 1.0 if hs > as_ else (0.5 if hs == as_ else 0.0)
    mov = abs(hs - as_)
    # Margin-of-victory multiplier (College-football style), tames blowouts.
    mult = math.log(mov + 1.0) * (2.2 / ((eh - ea) * 0.001 + 2.2))
    k = C.ELO_K[league] * clamp(mult, 0.5, 2.6)
    s["elo"][hid] = eh + k * (winner_h - exp_h)
    s["elo"][aid] = ea - k * (winner_h - exp_h)

    # Point ratings relative to a rolling league average.
    tot = hs + as_
    s["league_avg"] = tot if s["league_avg"] is None else (
        s["league_avg"] * (1 - 0.02) + tot * 0.02)
    base = s["league_avg"] / 2.0
    for tid, pf, pa in ((hid, hs, as_), (aid, as_, hs)):
        o = s["off"].get(tid)
        d = s["deff"].get(tid)
        o_new = (pf - base) if o is None else o * (1 - ALPHA) + (pf - base) * ALPHA
        d_new = (base - pa) if d is None else d * (1 - ALPHA) + (base - pa) * ALPHA
        s["off"][tid] = o_new
        s["deff"][tid] = d_new
    s["games"][hid] = s["games"].get(hid, 0) + 1
    s["games"][aid] = s["games"].get(aid, 0) + 1
    s["total_n"] = s.get("total_n", 0) + 1


# --------------------------------------------------------------------------
# Predictions
# --------------------------------------------------------------------------
def predict(league: str, event: dict, ratings: dict | None = None,
            cal: dict | None = None) -> dict:
    """Return a model estimate for one game: margin (home), total, sigma."""
    lg = C.LEAGUES[league]
    s = ratings if ratings is not None else load_state(league)
    cal = cal if cal is not None else load_calibration(league)
    hid, aid = event["home"]["id"], event["away"]["id"]
    r0 = C.ELO_START[league]
    eh = s["elo"].get(hid, r0)
    ea = s["elo"].get(aid, r0)
    gh = s["games"].get(hid, 0)
    ga = s["games"].get(aid, 0)
    games = min(gh, ga)

    hfa = 0.0 if event.get("neutral") else lg["hfa"]

    # --- Elo margin ---
    elo_margin = (eh - ea) * C.ELO_TO_POINTS[league] + hfa

    # --- Point-rating margin ---
    avg = s.get("league_avg") or _fallback_total(league)
    base = avg / 2.0
    have_rs = hid in s["off"] and aid in s["off"]
    if have_rs:
        # Shrink each rating toward the mean by sample size (a team with two
        # games has not earned a 40-point rating). k=5 is deliberately strong:
        # it keeps early-season college slates from producing fantasy edges.
        k = 5.0 if league in ("NCAAB", "NCAAF") else 4.0
        sh = lambda tid, v: v * (s["games"].get(tid, 0) / (s["games"].get(tid, 0) + k))  # noqa: E731
        o_h, d_h = sh(hid, s["off"][hid]), sh(hid, s["deff"][hid])
        o_a, d_a = sh(aid, s["off"][aid]), sh(aid, s["deff"][aid])
        rs_margin = (o_h + d_h) - (o_a + d_a)
        # A point-rating margin beyond 45% of a game's total is noise.
        rs_margin = clamp(rs_margin, -0.45 * avg, 0.45 * avg)
        rs_total = avg + o_h + d_a + o_a + d_h
        # Totals must not wander far from league average either.
        rs_total = clamp(rs_total, 0.80 * avg, 1.20 * avg)
    else:
        rs_margin = elo_margin
        rs_total = avg

    # Early season: trust Elo; later: trust the point ratings.
    w_rs = clamp(games / 14.0, 0.0, 0.62)
    margin = (1 - w_rs) * elo_margin + w_rs * rs_margin
    total = (1 - w_rs) * avg + w_rs * rs_total

    # --- Calibration from graded history ---
    n = cal.get("n", 0)
    if n >= 30:
        conf = clamp(n / 300.0, 0.0, 1.0)
        slope = 1.0 + (clamp(cal.get("slope", 1.0), 0.55, 1.6) - 1.0) * conf
        bias = cal.get("bias", 0.0) * conf
        margin = margin * slope - bias
        tbias = cal.get("total_bias", 0.0) * conf
        total = total - tbias

    # --- Uncertainty ---
    # Few games played => wider distribution. Calibration can widen/narrow it.
    unc = 1.0 + clamp((8 - games) / 8.0, 0, 1) * 0.55
    m_sd = lg["margin_sd"] * unc * (cal.get("margin_sd_scale") or 1.0)
    t_sd = lg["total_vol"] * (0.9 + 0.1 * unc) * (cal.get("total_sd_scale") or 1.0)

    # NHL scores are small integers; keep totals sane.
    if league == "NHL":
        total = clamp(total, 3.6, 8.2)
        margin = clamp(margin, -4.0, 4.0)

    return dict(
        margin=float(margin),
        total=float(total),
        margin_sd=float(m_sd),
        total_sd=float(t_sd),
        elo_home=float(eh), elo_away=float(ea),
        elo_margin=float(elo_margin),
        rs_margin=float(rs_margin),
        w_form=float(w_rs),
        games=int(games),
        hfa=float(hfa),
        league_avg=float(avg),
        calibrated=bool(n >= 30),
        cal_n=int(n),
    )


def apply_market_prior(league: str, pred: dict, odds: dict | None,
                       market_p_home: float | None = None) -> dict:
    """Blend the pure numbers model with the market.

    A market line is a very strong estimate of the same quantity our model is
    estimating. Treating it as a Bayesian prior stops a cold model from
    posting fantasy edges (and stops the site from being embarrassing):

        posterior = (1 - w) * model + w * market
        w = trust in the market, which shrinks as our sample grows and as the
            learned calibration slope shows the model is informative.
    """
    out = dict(pred)
    if not odds:
        out["market_weight"] = 0.0
        return out
    games = pred.get("games", 0)
    # Base trust in the market, by sample size.
    w = 0.62 if games < 3 else 0.50 if games < 7 else 0.40 if games < 12 else 0.32
    if league in ("NCAAB", "NCAAF"):
        # 350+ college teams share almost no common opponents early on, so the
        # market's number is far better information than our rating is.
        w = min(0.85, w + 0.16)
    if pred.get("calibrated"):
        w -= 0.05
    # If the market has a total and a spread, use both. Totals are the noisiest
    # thing our model estimates, so they get extra market weight.
    sp = odds.get("spread_home")
    tot = odds.get("total")
    # Totals are the hardest thing to model from game logs alone (pace, game
    # script, garbage time), so the market gets extra weight there.
    w_tot = clamp(w + 0.28, 0.55, 0.88)
    if sp is not None:
        out["margin"] = (1 - w) * pred["margin"] + w * (-float(sp))
    if tot is not None:
        out["total"] = (1 - w_tot) * pred["total"] + w_tot * float(tot)
    # Sanity gate: our uncertainty says how far a disagreement can plausibly
    # be real. Anything past ~1.3 sigma is model error, not edge, so we cap the
    # revision. The gate loosens automatically as calibration evidence grows.
    cal_conf = min(1.0, (pred.get("cal_n", 0) or 0) / 300.0)
    g_mul = ((1.05 if league in ("NCAAB", "NCAAF") else 0.95) + 0.9 * cal_conf)
    gate_m = g_mul * pred["margin_sd"]
    gate_t = (g_mul - 0.3) * pred["total_sd"]
    if sp is not None:
        mk_m = -float(sp)
        out["margin"] = clamp(out["margin"], mk_m - gate_m, mk_m + gate_m)
        out["gate_m"] = float(gate_m)
    if tot is not None:
        out["total"] = clamp(out["total"], float(tot) - gate_t, float(tot) + gate_t)
        out["gate_t"] = float(gate_t)

    if market_p_home is not None:
        p_model = 1.0 / (1.0 + math.exp(-pred["margin"] * pred.get("_k", 0.22)))
        p_post = (1 - w) * p_model + w * market_p_home
        out["win_prob_home_prior"] = float(p_post)
    out["market_weight"] = float(w)
    out["model_margin_raw"] = pred["margin"]
    out["model_total_raw"] = pred["total"]
    return out


def _fallback_total(league: str) -> float:
    return {"NFL": 45.0, "NCAAF": 55.0, "NCAAB": 148.0, "NHL": 6.2}[league]


def projected_score(league: str, pred: dict) -> tuple[float, float]:
    tot, mar = pred["total"], pred["margin"]
    return (tot + mar) / 2.0, (tot - mar) / 2.0


# --------------------------------------------------------------------------
# Calibration refit (the learning loop)
# --------------------------------------------------------------------------
def refit_calibration(league: str, graded: list[dict]) -> dict:
    """`graded` = list of {pred_margin, pred_total, actual_margin, actual_total}."""
    rows = [g for g in graded if g.get("pred_margin") is not None
            and g.get("actual_margin") is not None]
    n = len(rows)
    cal = load_calibration(league)
    cal["n"] = n
    if n < 20:
        write_json(_cal_path(league), cal)
        return cal

    # Bias: mean(actual - predicted), in favour of home.
    bias = sum(r["actual_margin"] - r["pred_margin"] for r in rows) / n
    cal["bias"] = round(bias, 3)

    # Slope: least squares of actual on predicted, shrunk toward 1.
    mx = sum(r["pred_margin"] for r in rows) / n
    my = sum(r["actual_margin"] for r in rows) / n
    num = sum((r["pred_margin"] - mx) * (r["actual_margin"] - my) for r in rows)
    den = sum((r["pred_margin"] - mx) ** 2 for r in rows)
    slope = (num / den) if den > 1e-6 else 1.0
    cal["slope"] = round(clamp(1.0 + (slope - 1.0) * 0.6, 0.55, 1.6), 4)

    # Residual spread vs the assumed spread -> scale the simulation sigma.
    res = [r["actual_margin"] - (mx + cal["slope"] * (r["pred_margin"] - mx)) for r in rows]
    sd = (sum(x * x for x in res) / max(1, n - 2)) ** 0.5
    assumed = C.LEAGUES[league]["margin_sd"]
    cal["resid_sd"] = round(sd, 3)
    cal["margin_sd_scale"] = round(clamp(sd / assumed, 0.75, 1.35), 4)

    trows = [r for r in rows if r.get("pred_total") and r.get("actual_total")]
    if len(trows) >= 20:
        m = len(trows)
        t_bias = sum(r["actual_total"] - r["pred_total"] for r in trows) / m
        cal["total_bias"] = round(t_bias, 3)
        tres = [r["actual_total"] - r["pred_total"] for r in trows]
        tsd = (sum(x * x for x in tres) / max(1, m - 1)) ** 0.5
        cal["total_sd"] = round(tsd, 3)
        cal["total_sd_scale"] = round(clamp(tsd / C.LEAGUES[league]["total_vol"], 0.8, 1.3), 4)

    cal["updated"] = date.today().isoformat()
    write_json(_cal_path(league), cal)
    return cal
