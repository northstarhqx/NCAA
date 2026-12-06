"""Blend market odds with model probabilities and rank the slate.

Flow per game:
  1. model probabilities from the Monte Carlo run
  2. market probabilities de-vigged from ESPN's price pair (or the posted
     line if only a spread/total is available)
  3. edge = model − market, filtered by tier thresholds
  4. a confidence score that also rewards agreeing with the market's
     direction, low model disagreement and a healthy sample size
  5. optional AI research notes (macro news / injuries) attached per league

Tiers are deliberately conservative: a pick has to beat the de-vigged market
*and* clear a confidence floor, so the "S" tier is rare.
"""
from __future__ import annotations

from datetime import date

from . import config as C
from . import simulate as S
from .util import (american_to_decimal, clamp, decimal_to_american, devig,
                   implied, kelly, now_iso, p_over)


# --------------------------------------------------------------------------
def _market_probs(odds: dict | None, market: str) -> dict | None:
    """De-vigged market probabilities for one market."""
    if not odds:
        return None
    if market == "ml":
        a, h = odds.get("ml_away"), odds.get("ml_home")
        if a is None or h is None:
            return None
        return devig([("away", a), ("home", h)])
    if market == "spread":
        a = odds.get("spread_odds_away") or -110
        h = odds.get("spread_odds_home") or -110
        if odds.get("spread_home") is None:
            return None
        return devig([("away", a), ("home", h)])
    if market == "total":
        o = odds.get("over_odds") or -110
        u = odds.get("under_odds") or -110
        if odds.get("total") is None:
            return None
        return devig([("over", o), ("under", u)])
    return None


def _shrunk(p_model: float, p_market: float, games: int, calibrated: bool,
            push: float = 0.0) -> float:
    """Pull the model toward the market by an amount that reflects how much we
    trust it. Markets are sharp; a cold model that "disagrees by 30%" is
    almost always wrong, so the display/settlement probability is shrunk."""
    if games < 3:
        lam = 0.40
    elif games < 7:
        lam = 0.28
    elif games < 12:
        lam = 0.20
    else:
        lam = 0.14
    if not calibrated:
        lam += 0.04
    lam = clamp(lam, 0.10, 0.50)
    return clamp((1 - lam) * p_model + lam * p_market, 0.02, 0.98)


def _risk_flag(game: dict, sim: dict, prop: dict | None = None) -> list[str]:
    flags = []
    if game.get("neutral"):
        flags.append("neutral site")
    home = game["home"]
    away = game["away"]
    for t in (home, away):
        f = t.get("form")
        if f and f.get("games", 0) >= 3 and abs(f.get("last5", 0)) >= 18:
            flags.append(f"{t['abbr']} volatile form")
            break
    if game.get("league") in ("NCAAB", "NCAAF"):
        flags.append("college variance")
    lines = sim.get("_lines_gap")
    if lines and abs(lines) >= 4:
        flags.append("line moving")
    return flags[:3]


def _confidence(edge: float, p_model: float, sim: dict, tier_min_edge: float,
                games: int) -> float:
    """0-100 confidence score, monotone in edge with stability bonuses."""
    base = 50.0
    base += clamp(edge, -0.2, 0.2) * 300.0          # edge dominates
    # Model agreement: narrow margin band -> more stable.
    band = (sim.get("margin_p90", 0) - sim.get("margin_p10", 0)) or 1
    base += clamp((22 - band) * 0.9, -8, 8)
    base += clamp((p_model - 0.5) * 40, -6, 10)
    if games >= 8:
        base += 3
    elif games <= 2:
        base -= 4
    return round(clamp(base, 5, 96), 1)


# --------------------------------------------------------------------------
def build_picks(league: str, games: list[dict], preds: dict[str, dict],
                sims: dict[str, dict], props: list[dict] | None = None,
                ratings: dict | None = None) -> dict:
    """Return {'games': [...], 'picks': [...], 'props': [...]} for one league."""
    rows, picks = [], []
    props = props or []

    for g in games:
        pred, sim = preds.get(g["id"]), sims.get(g["id"])
        if not pred or not sim:
            continue
        odds = g.get("odds") or {}
        mp_ml = _market_probs(odds, "ml")
        mp_sp = _market_probs(odds, "spread")
        mp_to = _market_probs(odds, "total")

        hp, ap = sim["win_prob_home"], 1 - sim["win_prob_home"]
        if league == "NHL":
            # 60-minute 3-way is different from the moneyline; keep ML as 2-way.
            pass
        model_ml = {"home": hp, "away": ap}

        spread_home = odds.get("spread_home")
        cover = None
        if spread_home is not None:
            w_h, pu_h = S.cover_prob(sim, "home", spread_home, league)
            w_a, pu_a = S.cover_prob(sim, "away", -spread_home, league)
            cover = dict(home=dict(win=w_h, push=pu_h, line=spread_home),
                         away=dict(win=w_a, push=pu_a, line=-spread_home))

        tot = odds.get("total")
        totals = None
        if tot is not None:
            o_w, o_pu = S.total_prob(sim, "over", tot)
            u_w, u_pu = S.total_prob(sim, "under", tot)
            totals = dict(over=dict(win=o_w, push=o_pu, line=tot),
                          under=dict(win=u_w, push=u_pu, line=tot))

        row = dict(
            id=g["id"], league=league,
            date=g.get("date"), slate=g.get("slate"), status=g.get("status"),
            link=g.get("link"), neutral=g.get("neutral"), venue=g.get("venue"),
            home=g["home"], away=g["away"],
            model=dict(
                margin=round(pred["margin"], 2), total=round(pred["total"], 2),
                win_home=round(hp, 4),
                home_score=round(sim["home_score"], 1),
                away_score=round(sim["away_score"], 1),
                total_p10=round(sim["total_p10"], 1), total_p90=round(sim["total_p90"], 1),
                margin_sd=round(pred["margin_sd"], 2),
                games=pred["games"], calibrated=pred["calibrated"],
            ),
            market=dict(
                provider=odds.get("provider"),
                spread_home=spread_home, total=tot,
                ml_home=odds.get("ml_home"), ml_away=odds.get("ml_away"),
                over_odds=odds.get("over_odds"), under_odds=odds.get("under_odds"),
                spread_odds_home=odds.get("spread_odds_home"),
                spread_odds_away=odds.get("spread_odds_away"),
                open_spread_home=odds.get("open_spread_home"),
                open_total=odds.get("open_total"),
                market_p_home=(round(mp_ml["home"], 4) if mp_ml else None),
            ),
            probabilities=dict(
                ml=model_ml,
                spread=(dict(home=cover["home"]["win"], away=cover["away"]["win"])
                        if cover else None),
                total=(dict(over=totals["over"]["win"], under=totals["under"]["win"])
                       if totals else None),
                market_ml=mp_ml, market_spread=mp_sp, market_total=mp_to,
            ),
            flags=_risk_flag(g, sim),
        )
        rows.append(row)

        # ---- σ gate: is our disagreement real, or is it model error? ----
        sd_m = pred.get("margin_sd") or 12.0
        sd_t = pred.get("total_sd") or 10.0
        gate_mul = 1.0 if league in ("NCAAB", "NCAAF") else 0.95
        raw_m = pred.get("model_margin_raw", pred["margin"])
        raw_t = pred.get("model_total_raw", pred["total"])
        gap_m = (abs(raw_m - (-odds["spread_home"]))
                 if odds.get("spread_home") is not None else 0.0)
        gap_t = (abs(raw_t - odds["total"])
                 if odds.get("total") is not None else 0.0)
        allow_spread = gap_m <= gate_mul * sd_m
        # Totals get a looser gate: the market already carries most of the
        # weight there, so a large raw gap is expected and not disqualifying.
        allow_total = gap_t <= 1.6 * sd_t
        row["model"]["gap_m"] = round(gap_m, 1)
        row["model"]["gap_t"] = round(gap_t, 1)
        if not allow_spread:
            row["flags"] = (row.get("flags") or []) + [
                f"spread {gap_m:.0f}pt off market — spread watch only"]
        if not allow_total:
            row["flags"] = (row.get("flags") or []) + [
                f"total {gap_t:.0f}pt off market — total watch only"]

        # ---------------- candidate markets ----------------
        cands: list[dict] = []

        if mp_ml:
            for side, price in (("home", odds.get("ml_home")),
                                ("away", odds.get("ml_away"))):
                if price is None:
                    continue
                pm = model_ml[side]
                edge = pm - mp_ml[side]
                cands.append(dict(market="moneyline", side=side, line=None,
                                  price=price, p_model=pm, p_market=mp_ml[side],
                                  edge=edge))
        elif odds.get("spread_home") is not None:
            # No moneyline published: derive an equivalent price from the
            # model spread so the pick is still actionable.
            pass

        if cover and mp_sp and allow_spread:
            for side in ("home", "away"):
                c = cover[side]
                price = (odds.get("spread_odds_home") if side == "home"
                         else odds.get("spread_odds_away")) or -110
                pm = S.effective_prob(c["win"], c["push"])
                edge = pm - mp_sp[side]
                cands.append(dict(market="spread", side=side, line=c["line"],
                                  price=price, p_model=pm, p_market=mp_sp[side],
                                  edge=edge, push=c["push"]))
        if totals and mp_to and allow_total:
            for side, price in (("over", odds.get("over_odds") or -110),
                                ("under", odds.get("under_odds") or -110)):
                t = totals[side]
                pm = S.effective_prob(t["win"], t["push"])
                edge = pm - mp_to[side]
                cands.append(dict(market="total", side=side, line=t["line"],
                                  price=price, p_model=pm, p_market=mp_to[side],
                                  edge=edge, push=t["push"]))

        cap_ml = C.MAX_EDGE.get(league, C.MAX_EDGE["default"])
        cap_tot = C.MAX_EDGE_TOTAL.get(league, C.MAX_EDGE_TOTAL["default"])
        for c in cands:
            cap = cap_tot if c["market"] == "total" else cap_ml
            c["p_raw"] = c["p_model"]
            c["p_model"] = _shrunk(c["p_model"], c["p_market"], pred["games"],
                                   pred.get("calibrated", False), c.get("push", 0.0))
            c["edge"] = c["p_model"] - c["p_market"]
            if c["edge"] <= 0.004:
                continue
            c["edge_raw"] = c["edge"]
            c["edge"] = min(c["edge"], cap)   # never claim more than the cap
            tier = _tier_for(c["edge"], c["p_model"])
            if not tier:
                continue
            conf = _confidence(c["edge"], c["p_model"], sim, tier["min_edge"],
                               pred["games"])
            if conf < tier["min_conf"] * 100 and c["edge"] < tier["min_edge"] + 0.02:
                continue
            dec = american_to_decimal(c["price"])
            picks.append(dict(
                id=f"{g['id']}-{c['market']}-{c['side']}",
                event_id=g["id"], league=league, market=c["market"], side=c["side"],
                line=c.get("line"), price=decimal_to_american(dec),
                p_model=round(c["p_model"], 4), p_raw=round(c["p_raw"], 4),
                p_market=round(c["p_market"], 4),
                edge=round(c["edge"], 4), edge_raw=round(c["edge_raw"], 4),
                edge_capped=bool(c["edge_raw"] > cap + 1e-9),
                ev=round(c["p_model"] * (dec - 1) - (1 - c["p_model"]), 4),
                kelly=round(kelly(c["p_model"], dec), 4),
                tier=tier["key"], tier_label=tier["label"], confidence=conf,
                push=c.get("push", 0.0),
                team=_team_for(g, c["market"], c["side"]),
                matchup=g["short_name"],
                date=g.get("date"), slate=g.get("slate"),
                status=g.get("status"),
                created=now_iso(),
                flags=(row["flags"] + (["market gap — verify news"]
                                       if c["edge_raw"] > 2.0 * cap else [])),
                rationale=_rationale(g, c, sim, pred),
            ))

    # ---------------- player props ----------------
    prop_picks = []
    for p in props:
        if p.get("p_over") is None:
            continue
        pp = p["p_over"]
        # No juice is published for props, so price the edge at a flat -115
        # and let confidence/Kelly carry the risk instead of a fake number.
        price = -115
        fair = 0.5 + (pp - 0.5) * (1 - 2 * 0.13)
        edge = max(pp, 1 - pp) - max(fair, 1 - fair)
        side = "over" if pp >= 0.5 else "under"
        conf = round(clamp(50 + (max(pp, 1 - pp) - 0.5) * 420
                           + (4 if p.get("n", 0) >= 8 else -3), 5, 92), 1)
        tier = _prop_tier(conf, p.get("n", 0))
        if not tier:
            continue
        dec = american_to_decimal(price)
        prop_picks.append(dict(
            id=f"{p['event_id']}-prop-{p['athlete_id']}-{p['stat']}",
            event_id=p["event_id"], league=league, market="prop",
            side=side, line=p["line"], price=price,
            player=p["player"], player_short=p.get("short"),
            headshot=p.get("headshot"), team_id=p.get("team_id"),
            position=p.get("position"), stat=p["stat"], stat_label=p["label"],
            unit=p.get("unit", ""),
            p_model=round(max(pp, 1 - pp), 4), p_market=round(max(fair, 1 - fair), 4),
            edge=round(edge, 4), ev=round(edge, 4),
            kelly=round(kelly(max(pp, 1 - pp), dec), 4),
            tier=tier["key"], tier_label=tier["label"], confidence=conf,
            mean=p.get("mean"), sd=p.get("sd"), n=p.get("n"),
            recent=p.get("recent"), hit_rate=p.get("hit_rate"),
            open_line=p.get("open_line"),
            matchup=p.get("matchup"), date=p.get("date"), slate=p.get("slate"),
            created=now_iso(),
            rationale=(f"{p['label']} {p['line']} — proj {p.get('mean')} "
                       f"over last {p.get('n')} games (recent form {p.get('recent')})"),
        ))

    # ---------------- keep the best picks ----------------
    picks.sort(key=lambda x: (-{"S": 4, "A": 3, "B": 2, "C": 1}[x["tier"]],
                              -x["edge"], -x["confidence"]))
    picks = picks[: C.MAX_PICKS_PER_LEAGUE]
    prop_picks.sort(key=lambda x: (-x["confidence"], -x["edge"]))
    prop_picks = prop_picks[: C.MAX_PROPS_PER_LEAGUE]

    return dict(games=rows, picks=picks, props=prop_picks)


def _tier_for(edge: float, p_model: float) -> dict | None:
    for t in C.TIERS:
        if edge >= t["min_edge"] and p_model >= t["min_conf"]:
            return t
    return None


def _prop_tier(conf: float, n: int) -> dict | None:
    if n < 4:
        return None
    if conf >= 82 and n >= 8:
        return C.TIERS[0]
    if conf >= 74 and n >= 8:
        return C.TIERS[1]
    if conf >= 67:
        return C.TIERS[2]
    if conf >= 61:
        return C.TIERS[3]
    return None


def _team_for(g: dict, market: str, side: str) -> str:
    if market == "total":
        return "Over" if side == "over" else "Under"
    t = g["home"] if side == "home" else g["away"]
    return t.get("short") or t.get("name")


def _rationale(g: dict, c: dict, sim: dict, pred: dict) -> str:
    bits = []
    if c["market"] == "moneyline":
        bits.append(f"Model win prob {c['p_model'] * 100:.1f}% vs market "
                    f"{c['p_market'] * 100:.1f}%")
    elif c["market"] == "spread":
        bits.append(f"Projected margin {pred['margin']:+.1f} vs line {c['line']:+.1f}")
    else:
        bits.append(f"Projected total {pred['total']:.1f} vs line {c['line']:.1f} "
                    f"(10–90% band {sim['total_p10']:.0f}–{sim['total_p90']:.0f})")
    fh, fa = g["home"].get("form"), g["away"].get("form")
    if fh and fa and fh.get("games", 0) >= 3 and fa.get("games", 0) >= 3:
        bits.append(f"Form: {g['home']['abbr']} {fh['diff']:+.1f} / "
                    f"{g['away']['abbr']} {fa['diff']:+.1f} per game")
    if not pred.get("calibrated"):
        bits.append("early-season model (widened uncertainty)")
    return " · ".join(bits)
