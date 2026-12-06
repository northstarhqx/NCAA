"""Monte Carlo game simulation.

Each game is simulated N times:
  * neutral-site or home-field adjusted team strength,
  * a normal margin for football/basketball,
  * for NHL: a Poisson goal process (regulation, then OT/shootout) so
    regulation ties, puck lines and 60-minute markets come out right,
  * a correlated total (margin and total share a latent "pace" factor),
  * empirical quantile bands for the projected score.

Outputs feed the picks engine: win probabilities, cover probabilities and
push-aware spread numbers, and player stat quantiles for prop edges.
"""
from __future__ import annotations

import math

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy is in requirements
    np = None

from . import config as C
from .util import clamp

CORR_MARGIN_TOTAL = 0.18


def _rng(seed: int | None = None):
    return np.random.default_rng(seed)


def simulate_game(league: str, pred: dict, n: int | None = None,
                  seed: int | None = None) -> dict:
    """Return simulation summary for one game."""
    n = int(n or C.SIMS_DEFAULT)
    n = max(1000, min(n, C.SIMS_MAX))
    rng = _rng(seed)
    lg = C.LEAGUES[league]
    mu_m, mu_t = pred["margin"], pred["total"]
    sd_m, sd_t = pred["margin_sd"], pred["total_sd"]

    if league == "NHL":
        return _sim_nhl(pred, n, rng)

    # Correlated draws: margin and total share a common pace factor.
    z1 = rng.standard_normal(n)
    z2 = rng.standard_normal(n)
    zc = CORR_MARGIN_TOTAL * z1 + math.sqrt(1 - CORR_MARGIN_TOTAL ** 2) * z2
    margins = mu_m + sd_m * z1
    totals = mu_t + sd_t * zc
    totals = np.maximum(totals, 0.5)
    home = (totals + margins) / 2.0
    away = (totals - margins) / 2.0

    if lg.get("ties_possible"):
        # NFL ties are rare but real; nudge exact zero margins into a tie band.
        ties = float(np.mean(np.abs(margins) < 0.001))

    q = lambda a, p: float(np.quantile(a, p))  # noqa: E731
    return dict(
        n=n,
        win_prob_home=float(np.mean(margins > 0)),
        tie_prob=float(np.mean(np.abs(margins) < 1e-9)),
        mu_margin=float(mu_m),
        mu_total=float(mu_t),
        home_score=q(home, 0.5), away_score=q(away, 0.5),
        home_p10=q(home, 0.10), home_p90=q(home, 0.90),
        away_p10=q(away, 0.10), away_p90=q(away, 0.90),
        total_p10=q(totals, 0.10), total_p50=q(totals, 0.5), total_p90=q(totals, 0.90),
        margin_p10=q(margins, 0.10), margin_p90=q(margins, 0.90),
        _margins=margins, _totals=totals,
    )


def _sim_nhl(pred: dict, n: int, rng) -> dict:
    """Poisson goals with a log-strength adjustment for the margin."""
    mu_t = pred["total"]
    mu_m = pred["margin"]
    lam_h = max(0.4, (mu_t + mu_m) / 2.0)
    lam_a = max(0.4, (mu_t - mu_m) / 2.0)
    gh = rng.poisson(lam_h, n)
    ga = rng.poisson(lam_a, n)

    # Regulation result; ties go to OT/SO — stronger team wins a bit more.
    reg_margin = gh - ga
    tie = reg_margin == 0
    p_home_ot = 1.0 / (1.0 + math.exp(-(mu_m) * 1.5)) * 0.52 + 0.02
    ot_home = rng.random(n) < clamp(p_home_ot, 0.35, 0.65)
    home_win = (reg_margin > 0) | (tie & ot_home)

    # Final score: OT/SO adds a goal to the winner when needed.
    final_gh = gh + (tie & home_win).astype(int)
    final_ga = ga + (tie & ~home_win).astype(int)
    totals = final_gh + final_ga
    margins = final_gh - final_ga

    q = lambda a, p: float(np.quantile(a, p))  # noqa: E731
    return dict(
        n=n,
        win_prob_home=float(np.mean(home_win)),
        tie_prob=0.0,
        reg_tie_prob=float(np.mean(tie)),
        mu_margin=float(np.mean(margins)),
        mu_total=float(np.mean(totals)),
        regulation_total_mean=float(np.mean(gh + ga)),
        home_score=q(final_gh, 0.5), away_score=q(final_ga, 0.5),
        home_p10=q(final_gh, 0.10), home_p90=q(final_gh, 0.90),
        away_p10=q(final_ga, 0.10), away_p90=q(final_ga, 0.90),
        total_p10=q(totals, 0.10), total_p50=q(totals, 0.5), total_p90=q(totals, 0.90),
        margin_p10=q(margins, 0.10), margin_p90=q(margins, 0.90),
        _margins=margins, _totals=totals,
        _final_h=final_gh, _final_a=final_ga,
    )


# --------------------------------------------------------------------------
# Market probabilities derived from simulations
# --------------------------------------------------------------------------
def cover_prob(sim: dict, side: str, line: float, league: str) -> tuple[float, float]:
    """P(cover) and P(push) for `side` at `line` (line is that side's number)."""
    m = sim["_margins"]  # home margin
    adj = m + line if side == "home" else -m + line
    n = len(adj)
    win = float((adj > 1e-9).sum()) / n
    push = float((abs(adj) <= 1e-9).sum()) / n
    if league == "NHL":
        # Puck-line pushes basically never happen but keep the maths honest.
        pass
    return win, push


def total_prob(sim: dict, side: str, line: float) -> tuple[float, float]:
    t = sim["_totals"]
    n = len(t)
    if side == "over":
        win = float((t > line + 1e-9).sum()) / n
        push = float((abs(t - line) <= 1e-9).sum()) / n
    else:
        win = float((t < line - 1e-9).sum()) / n
        push = float((abs(t - line) <= 1e-9).sum()) / n
    return win, push


def effective_prob(win: float, push: float) -> float:
    """Push-aware probability for edge/EV maths."""
    return win / (1.0 - push) if push < 0.999 else 0.5


def prop_quantiles(log_rows: list, line: float, stat: str, venue_factor: float = 1.0,
                   n: int | None = None, seed: int | None = None) -> dict & None:
    """Player stat distribution -> P(over). Uses only past games (no lookahead
    when grading, because the caller passes the log *before* the game)."""
    vals = [v for _, v in log_rows if v is not None]
    if len(vals) < 3:
        return None
    arr = np.array(vals, dtype=float) * venue_factor
    mu = float(arr.mean())
    sd = float(arr.std(ddof=1)) if len(arr) > 1 else max(1.0, mu * 0.4)
    # Shrink the mean toward the median with small samples, widen sd a bit.
    if len(arr) < 8:
        med = float(np.median(arr))
        w = len(arr) / 8.0
        mu = mu * w + med * (1 - w)
        sd *= 1.15
    sd = max(sd, _min_sd(stat))
    p_over_ = 1.0 - _ncdf(line, mu, sd)
    return dict(mean=round(mu, 2), sd=round(sd, 2), n=len(arr),
                p_over=float(p_over_), p_under=float(1 - p_over_),
                recent=round(float(np.mean(arr[-5:])), 2),
                hit_rate=float(np.mean(arr > line)))


def _min_sd(stat: str) -> float:
    return {"passingYards": 35.0, "rushingYards": 14.0, "receivingYards": 14.0,
            "receptions": 1.1, "completions": 3.0, "passingTouchdowns": 0.8,
            "rushingAttempts": 2.6, "points": 3.2, "rebounds": 1.8,
            "assists": 1.4, "pointsRebounds": 4.0, "shotsOnGoal": 0.9,
            "goals": 0.45, "saves": 3.0, "sacks": 0.45}.get(stat, 1.0)


def _ncdf(x, mu, sd):
    return 0.5 * (1.0 + math.erf((x - mu) / (sd * math.sqrt(2))))
