"""Build the static site payload.

`web/data.json` is everything the front-end needs (one file, no API keys, no
client-side network calls). It is rebuilt after every daily run.
"""
from __future__ import annotations

import json
from datetime import date

from . import config as C
from . import grade as G
from . import models as M
from .util import iso, now_iso, read_json, write_json

WEB = C.ROOT / "web"


def _lifetime() -> dict:
    history = G.load_all_history()
    s = G.summary(history)
    return s


def build_site() -> dict:
    today = date.today()
    picks_files = sorted(C.PICKS.glob("*.json"))
    latest = read_json(picks_files[-1]) if picks_files else {}
    recent_days = []
    for f in picks_files[-8:][::-1]:
        d = read_json(f) or {}
        rec = read_json(C.HIST / f.name) or {}
        graded = [p for p in (rec.get("picks") or [])
                  if p.get("result") in ("win", "loss", "push")]
        recent_days.append(dict(
            date=d.get("date"),
            games=(d.get("summary") or {}).get("games", 0),
            picks=(d.get("summary") or {}).get("picks", 0),
            props=(d.get("summary") or {}).get("props", 0),
            graded=len(graded),
            wins=sum(1 for p in graded if p["result"] == "win"),
            losses=sum(1 for p in graded if p["result"] == "loss"),
            units=round(sum(p.get("profit") or 0 for p in graded), 2),
        ))

    ratings = {}
    for lg in C.LEAGUE_ORDER:
        st = M.load_state(lg)
        cal = M.load_calibration(lg)
        elo = st.get("elo") or {}
        top = sorted(elo.items(), key=lambda kv: -kv[1])[:12]
        names = _team_names(lg)
        ratings[lg] = dict(
            teams=[dict(id=k, name=names.get(k, k), elo=round(v, 1),
                        games=(st.get("games") or {}).get(k, 0))
                   for k, v in top],
            calibration=dict(n=cal.get("n", 0), bias=cal.get("bias"),
                             slope=cal.get("slope"),
                             margin_sd_scale=cal.get("margin_sd_scale"),
                             total_bias=cal.get("total_bias"),
                             updated=cal.get("updated")),
            games_ingested=st.get("total_n", 0),
        )

    payload = dict(
        generated=now_iso(),
        date=latest.get("date") or iso(today),
        sims=latest.get("sims"),
        providers=latest.get("providers"),
        leagues=latest.get("leagues") or {},
        summary=latest.get("summary") or {},
        performance=_lifetime(),
        recent_days=recent_days,
        ratings=ratings,
        tiers=[dict(key=t["key"], label=t["label"], emoji=t["emoji"],
                    min_edge=t["min_edge"]) for t in C.TIERS],
        config=dict(
            leagues={k: dict(name=v["name"], icon=v["icon"]) for k, v in C.LEAGUES.items()},
            sims=C.SIMS_DEFAULT,
            max_picks=C.MAX_PICKS_PER_DAY,
        ),
    )
    write_json(WEB / "data.json", payload)
    data_js = "window.SD_DATA = " + json.dumps(payload, separators=(",", ":")) + ";"
    with open(WEB / "data.js", "w") as f:
        f.write(data_js + "\n")

    # A single self-contained file with the data inlined — handy for offline
    # viewing, sharing and for previews that cannot fetch sibling files.
    try:
        html = (WEB / "index.html").read_text()
        inline = html.replace('<script src="data.js"></script>',
                              "<script>" + data_js + "</script>")
        (WEB / "preview.html").write_text(inline)
    except Exception:
        pass
    return payload


def _team_names(league: str) -> dict:
    """team_id -> name, from the local results digest and recent pick payloads.
    No network calls: the digest already carries every team it has seen."""
    names: dict[str, str] = {}
    try:
        from . import history as H
        dig = H.load(league)
        for rows in (dig.get("days") or {}).values():
            for g in rows:
                for side in ("home", "away"):
                    t = g.get(side) or {}
                    if t.get("id"):
                        names[t["id"]] = t.get("name") or t.get("abbr") or str(t["id"])
    except Exception:
        pass
    for f in sorted(C.PICKS.glob("*.json"))[-8:]:
        d = read_json(f) or {}
        for blk in [(d.get("leagues") or {}).get(league) or {}]:
            for g in blk.get("games") or []:
                for side in ("home", "away"):
                    t = g.get(side) or {}
                    if t.get("id"):
                        nm = t.get("name") or t.get("short")
                        if nm and not str(nm).isdigit():
                            names[str(t["id"])] = nm
    return names
