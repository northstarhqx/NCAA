"""ESPN ingestion: scoreboards, odds, props, injuries, player logs, news.

Everything here is free and keyless. All functions are defensive: a league
that has no games today, or a market ESPN doesn't price, returns empty data
instead of raising.
"""
from __future__ import annotations

import re
from datetime import date

from . import config as C
from .util import (american_to_decimal, core, get_json, get_json_soft, iso,
                   now_iso, us_game_date)

# ESPN prop market name -> (stat key, human label, unit)
PROP_MAP = {
    "Total Passing Yards (incl. overtime)": ("passingYards", "Passing Yards", "yds"),
    "Total Passing Touchdowns (incl. overtime)": ("passingTouchdowns", "Passing TDs", "TD"),
    "Total Pass Completions (incl. overtime)": ("completions", "Completions", ""),
    "Total Rushing Yards (incl. overtime)": ("rushingYards", "Rushing Yards", "yds"),
    "Total Carries (incl. overtime)": ("rushingAttempts", "Carries", ""),
    "Total Receiving Yards (incl. overtime)": ("receivingYards", "Receiving Yards", "yds"),
    "Total Receptions (incl. overtime)": ("receptions", "Receptions", ""),
    "Total Sacks (incl. overtime)": ("sacks", "Sacks", ""),
    "Total Points (incl. overtime)": ("points", "Points", "pts"),
    "Total Rebounds (incl. overtime)": ("rebounds", "Rebounds", ""),
    "Total Assists (incl. overtime)": ("assists", "Assists", ""),
    "Total Points+Rebounds (incl. overtime)": ("pointsRebounds", "Pts+Reb", ""),
    "Total Shots on Goal (incl. overtime)": ("shotsOnGoal", "Shots on Goal", "SOG"),
    "Total Goals (incl. overtime)": ("goals", "Goals", ""),
    "Total Saves (incl. overtime)": ("saves", "Saves", ""),
}

_STAT_ALIASES = {
    "pointsRebounds": ("points", "rebounds"),
    "shotsOnGoal": ("shotsOnGoal", "shots"),
}

STAT_RE = re.compile(r"[^a-zA-Z0-9]+")


# --------------------------------------------------------------------------
# Scoreboard
# --------------------------------------------------------------------------
def _scoreboard_url(lg: dict, day: date | None, groups=None) -> str:
    url = C.ESPN_SITE.format(path=lg["espn_path"])
    q = [f"limit={lg['max_events']}"]
    if day:
        q.insert(0, f"dates={day.strftime('%Y%m%d')}")
    g = groups if groups is not None else lg.get("groups")
    if g:
        q.append(f"groups={g}")
    return url + "?" + "&".join(q)


def _parse_event(ev: dict, league_key: str) -> dict | None:
    try:
        comp = ev["competitions"][0]
        teams = {}
        for c in comp["competitors"]:
            recs = {r.get("type"): r.get("summary") for r in c.get("records", []) or []}
            team = c["team"]
            teams[c["homeAway"]] = dict(
                id=str(team.get("id")),
                abbr=team.get("abbreviation") or team.get("shortDisplayName", "")[:4],
                name=team.get("displayName") or team.get("name"),
                short=team.get("shortDisplayName") or team.get("name"),
                logo=(team.get("logo") or (team.get("logos") or [{}])[0].get("href", "")),
                score=(c.get("score") if str(c.get("score", "")).strip() != "" else None),
                winner=bool(c.get("winner")),
                record=recs.get("total") or recs.get("overall"),
                home_record=recs.get("home"),
                away_record=recs.get("road"),
                conference_record=recs.get("vsconf"),
                form=comp.get("_form", {}).get(c["homeAway"]),
            )
        if "home" not in teams or "away" not in teams:
            return None
        st = comp.get("status", {}).get("type", {})
        status = st.get("name", "")
        detail = comp.get("status", {}).get("displayClock")
        venue = (comp.get("venue") or {}).get("fullName")
        vaddr = (comp.get("venue") or {}).get("address") or {}
        vdetail = dict(city=vaddr.get("city"), state=vaddr.get("state"),
                       indoor=bool((comp.get("venue") or {}).get("indoor")))
        neutral = bool(comp.get("neutralSite"))
        odds = _parse_site_odds(comp.get("odds"))
        for t in teams.values():
            if t["score"] is not None:
                try:
                    t["score"] = int(t["score"])
                except (TypeError, ValueError):
                    t["score"] = None
        return dict(
            id=str(ev["id"]),
            league=league_key,
            date=ev.get("date"),
            slate=iso(us_game_date(ev["date"])) if ev.get("date") else None,
            name=ev.get("name") or f"{teams['away']['name']} at {teams['home']['name']}",
            short_name=f"{teams['away']['abbr']} @ {teams['home']['abbr']}",
            status=status,
            completed=bool(st.get("completed")) or status == "STATUS_FINAL",
            live=("IN_PROGRESS" in status) or status in ("STATUS_HALFTIME",),
            status_detail=detail,
            neutral=neutral,
            venue=venue,
            _venue_detail=vdetail,
            broadcast=((comp.get("broadcasts") or [{}])[0].get("names") or [None])[0],
            home=teams["home"],
            away=teams["away"],
            odds=odds,
            link=((ev.get("links") or [{}])[0].get("href")
                  if ev.get("links") else None),
        )
    except Exception:
        return None


def _parse_site_odds(odds_list) -> dict | None:
    """The scoreboard `odds` block (populated for NFL; sometimes others)."""
    if not odds_list:
        return None
    o = odds_list[0]
    if not isinstance(o, dict):
        return None
    out = dict(provider=(o.get("provider") or {}).get("name"),
               spread=None, spread_away=None, spread_home=None,
               total=o.get("overUnder"), ml_home=None, ml_away=None,
               spread_odds_home=None, spread_odds_away=None,
               over_odds=None, under_odds=None)
    try:
        sp = o.get("spread")
        if sp is not None:
            sp = float(sp)
            # ESPN's spread is stated from the favourite's perspective.
            fave_home = (o.get("homeTeamOdds") or {}).get("favorite")
            out["spread_home"] = -abs(sp) if fave_home else abs(sp)
            out["spread_away"] = abs(sp) if fave_home else -abs(sp)
        for side in ("home", "away"):
            d = o.get(f"{side}TeamOdds") or {}
            cur = (d.get("current") or {})
            ml = d.get("moneyLine")
            if ml is None:
                ml = ((cur.get("moneyLine") or {}).get("alternateDisplayValue"))
            out[f"ml_{side}"] = _num(ml)
            out[f"spread_odds_{side}"] = _num((cur.get("spread") or {}).get("american")) or -110
        cur = o.get("current") or {}
        out["over_odds"] = _num(((cur.get("over") or {}).get("american"))) or -110
        out["under_odds"] = _num(((cur.get("under") or {}).get("american"))) or -110
        if out["total"] is None:
            tot = (cur.get("total") or {}).get("alternateDisplayValue")
            out["total"] = _num(tot)
        if out["ml_home"] is None:
            out["ml_home"] = _num((o.get("homeTeamOdds") or {}).get("moneyLine"))
        if out["ml_away"] is None:
            out["ml_away"] = _num((o.get("awayTeamOdds") or {}).get("moneyLine"))
    except Exception:
        pass
    if all(out.get(k) is None for k in ("spread_home", "total", "ml_home", "ml_away")):
        return None
    return out


def _num(v):
    if v is None:
        return None
    try:
        return float(str(v).replace("+", "").replace("½", ".5"))
    except (TypeError, ValueError):
        return None


def fetch_scoreboard(league_key: str, day: date | None, include_form: bool = True) -> list[dict]:
    lg = C.LEAGUES[league_key]
    events: list[dict] = []
    seen: set[str] = set()

    groups_list = lg.get("fanout_groups") or [lg.get("groups")]
    for g in groups_list:
        data = get_json_soft(_scoreboard_url(lg, day, g), default={"events": []})
        for ev in data.get("events", []) or []:
            e = _parse_event(ev, league_key)
            if e and e["id"] not in seen:
                seen.add(e["id"])
                events.append(e)
        # If the group fan-out returned a full slate we can stop early.
        if g is None and len(events) >= 20 and not lg.get("fanout_groups"):
            break

    if not events:
        return []

    if include_form:
        try:
            add_recent_form(league_key, events)
        except Exception:
            pass

    # Attach odds from the core API when the board didn't carry them.
    for e in events:
        if not e.get("odds"):
            try:
                e["odds"] = fetch_core_odds(league_key, e["id"])
            except Exception:
                e["odds"] = None
    return events


# --------------------------------------------------------------------------
# Recent form (team scoring + pace) from the last 10 finals
# --------------------------------------------------------------------------
def add_recent_form(league_key: str, events: list[dict]) -> None:
    """Attach each team's recent scoring profile from the persistent digest."""
    from . import history as H
    try:
        fm = H.form_map(league_key)
    except Exception:
        return
    for e in events:
        for side in ("home", "away"):
            t = e[side]
            t["form"] = fm.get(t["id"])


# --------------------------------------------------------------------------
# Odds from the core API (works for NCAAB / NCAAF / NHL where the board is bare)
# --------------------------------------------------------------------------
def fetch_core_odds(league_key: str, event_id: str) -> dict | None:
    lg = C.LEAGUES[league_key]
    base = C.ESPN_CORE.format(sport=lg["sport"], league=lg["league"])
    url = f"{base}/events/{event_id}/competitions/{event_id}/odds"
    data = get_json_soft(url, default=None)
    if not data or not data.get("items"):
        return None

    # Prefer the book ESPN itself prices, else the first one.
    items = data["items"]
    items.sort(key=lambda i: (i.get("provider", {}).get("priority", 99)))
    it = items[0]
    try:
        d = get_json(core(it["$ref"]))
    except Exception:
        return None

    out = dict(
        provider=(d.get("provider") or {}).get("name") or (it.get("provider") or {}).get("name"),
        total=_num(d.get("overUnder")),
        spread_home=None, spread_away=None,
        ml_home=_num((d.get("homeTeamOdds") or {}).get("moneyLine")),
        ml_away=_num((d.get("awayTeamOdds") or {}).get("moneyLine")),
        spread_odds_home=_num((d.get("homeTeamOdds") or {}).get("spreadOdds")),
        spread_odds_away=_num((d.get("awayTeamOdds") or {}).get("spreadOdds")),
        over_odds=_num(d.get("overOdds")),
        under_odds=_num(d.get("underOdds")),
        open_spread_home=None, open_total=None,
        meta={},
    )
    sp = _num(d.get("spread"))
    if sp is not None:
        fave_home = (d.get("homeTeamOdds") or {}).get("favorite")
        if fave_home is None:
            fave_home = bool((d.get("details") or "").find("home") >= 0)
        out["spread_home"] = -abs(sp) if fave_home else abs(sp)
        out["spread_away"] = -out["spread_home"]
    opn = d.get("open") or {}
    ps = _num(((opn.get("homeTeamOdds") or {}).get("pointSpread") or {}).get("american")
              if isinstance(opn.get("homeTeamOdds"), dict) else None)
    if ps is not None:
        out["open_spread_home"] = ps
    ot = _num(((opn.get("total") or {}).get("alternateDisplayValue")))
    if ot is not None:
        out["open_total"] = ot
    out["meta"] = dict(details=d.get("details"), provider_id=(d.get("provider") or {}).get("id"),
                       last_updated=now_iso(), prop_ref=(d.get("propBets") or {}).get("$ref"))
    return out


# --------------------------------------------------------------------------
# Player props (player + book line + opening line; no juice exposed)
# --------------------------------------------------------------------------
def fetch_props(league_key: str, event: dict) -> list[dict]:
    lg = C.LEAGUES[league_key]
    odds = event.get("odds") or {}
    ref = (odds.get("meta") or {}).get("prop_ref")
    if not ref:
        # Try to discover it from the provider endpoint.
        o = fetch_core_odds(league_key, event["id"])
        if not o:
            return []
        event["odds"] = o
        ref = (o.get("meta") or {}).get("prop_ref")
        if not ref:
            return []
    data = get_json_soft(core(ref), default=None)
    if not data or not data.get("items"):
        return []
    items = data["items"]
    if len(items) > 900:
        items = items[:900]

    athletes: dict[str, dict] = {}
    out: list[dict] = []
    for it in items:
        tname = (it.get("type") or {}).get("name")
        mapped = PROP_MAP.get(tname)
        if not mapped:
            continue
        stat, label, unit = mapped
        cur = _num(((it.get("current") or {}).get("target") or {}).get("value"))
        opn = _num(((it.get("open") or {}).get("target") or {}).get("value"))
        if cur is None:
            continue
        aref = (it.get("athlete") or {}).get("$ref")
        if not aref:
            continue
        aref = core(aref)
        if aref not in athletes:
            a = get_json_soft(aref, default={}) or {}
            team_ref = (a.get("team") or {}).get("$ref", "")
            m = re.search(r"/teams/(\d+)", team_ref)
            athletes[aref] = dict(
                id=str(a.get("id")),
                name=a.get("displayName") or a.get("fullName") or "Unknown",
                short=a.get("shortName") or a.get("displayName"),
                team_id=m.group(1) if m else None,
                position=(a.get("position") or {}).get("abbreviation"),
                headshot=(a.get("headshot") or {}).get("href"),
            )
        ath = athletes[aref]
        if not ath.get("id"):
            continue
        out.append(dict(
            league=league_key, event_id=event["id"], athlete_id=ath["id"],
            player=ath["name"], short=ath["short"], team_id=ath["team_id"],
            position=ath["position"], headshot=ath.get("headshot"),
            stat=stat, label=label, unit=unit, line=cur, open_line=opn,
            market=tname, updated=it.get("lastUpdated"),
        ))
    return out


# --------------------------------------------------------------------------
# Player game logs (for prop modelling)
# --------------------------------------------------------------------------
def fetch_player_log(league_key: str, athlete_id: str) -> dict:
    lg = C.LEAGUES[league_key]
    url = C.ESPN_COMMON.format(path=lg["espn_path"]) + f"/athletes/{athlete_id}/gamelog"
    data = get_json_soft(url, default=None)
    if not data:
        return {}
    idx: dict[str, int] = {}
    for i, n in enumerate(data.get("names") or []):
        idx.setdefault(n, i)
    rows: list[dict] = []
    for st in data.get("seasonTypes") or []:
        for cat in st.get("categories") or []:
            for ev in cat.get("events") or []:
                stats = ev.get("stats") or []
                rec = {}
                for name, i in idx.items():
                    if i < len(stats):
                        try:
                            rec[name] = float(str(stats[i]).replace(",", ""))
                        except (TypeError, ValueError):
                            pass
                if rec:
                    rec["_event"] = ev.get("eventId")
                    rows.append(rec)
    out = {"games": len(rows), "by_stat": {}}
    wanted = {v[0] for v in PROP_MAP.values()} | {"receivingYards", "receptions",
                                                 "rebounds", "assists", "goals",
                                                 "saves", "shotsOnGoal"}
    for w in wanted:
        pairs = []
        for r in rows:
            if w == "pointsRebounds":
                if "points" in r and "rebounds" in r:
                    pairs.append([r.get("_event"), r["points"] + r["rebounds"]])
            elif w in r:
                pairs.append([r.get("_event"), r[w]])
        if pairs:
            out["by_stat"][w] = pairs   # [[event_id, value], ...]
    return out


def player_log_cached(league_key: str, athlete_id: str, ttl_hours: int = 12) -> dict:
    import time
    p = C.STATE / "players"
    p.mkdir(parents=True, exist_ok=True)
    f = p / f"{league_key}_{athlete_id}.json"
    if f.exists() and (time.time() - f.stat().st_mtime) < ttl_hours * 3600:
        try:
            import json
            return json.loads(f.read_text())
        except Exception:
            pass
    data = fetch_player_log(league_key, athlete_id)
    try:
        import json
        f.write_text(json.dumps(data))
    except Exception:
        pass
    return data


# --------------------------------------------------------------------------
# Injuries (NFL + NHL; NCAAB/NCAAF are sparse)
# --------------------------------------------------------------------------
def fetch_injuries(league_key: str) -> dict[str, list[dict]]:
    lg = C.LEAGUES[league_key]
    url = C.ESPN_INJURIES.format(path=lg["espn_path"])
    data = get_json_soft(url, default={}) or {}
    out: dict[str, list[dict]] = {}
    for team in data.get("injuries") or []:
        tid = str(team.get("id"))
        rows = []
        for inj in team.get("injuries") or []:
            ath = inj.get("athlete") or {}
            rows.append(dict(
                player=ath.get("displayName") or ath.get("fullName"),
                position=(ath.get("position") or {}).get("abbreviation"),
                status=inj.get("status") or (inj.get("type") or {}).get("name"),
                detail=(inj.get("details") or {}).get("type"),
                comment=(inj.get("shortComment") or "")[:240],
            ))
        if rows:
            out[tid] = rows
    return out


# --------------------------------------------------------------------------
# News
# --------------------------------------------------------------------------
def fetch_news(league_key: str, limit: int = 12) -> list[dict]:
    lg = C.LEAGUES[league_key]
    url = C.ESPN_NEWS.format(path=lg["espn_path"]) + f"?limit={limit}"
    data = get_json_soft(url, default={}) or {}
    out = []
    for a in (data.get("articles") or [])[:limit]:
        out.append(dict(
            headline=a.get("headline"),
            description=(a.get("description") or "")[:300],
            published=a.get("published"),
            link=((a.get("links") or {}).get("web") or {}).get("href"),
            image=((a.get("images") or [{}])[0].get("url") if a.get("images") else None),
        ))
    return out
