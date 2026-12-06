"""Optional AI research layer — hybrid, and completely free by default.

Design:
  * **Local model** (Ollama / llama.cpp / LM Studio / anything OpenAI-shaped)
    is used first when `LOCAL_LLM_URL` is set. Zero cost, private, offline.
  * **Web model** is used only when a key is provided (`OPENAI_API_KEY`, or
    Groq/OpenRouter/any OpenAI-compatible endpoint via `OPENAI_BASE_URL`).
    It is reserved for *research synthesis*: injuries, travel, rest, weather,
    line movement narratives — things a numbers model cannot see.
  * With neither configured, the site still works: `heuristic_brief()` builds
    a deterministic briefing from the structured data we already fetched.

No key is ever required for the site to publish.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import config as C
from .util import get_json_soft, now_iso

SYSTEM = (
    "You are a sports betting research analyst. You are given structured data "
    "(matchups, model probabilities, market odds, injury reports, news "
    "headlines). Write a tight, factual briefing. Rules: never invent player "
    "news that is not in the supplied data; flag uncertainty explicitly; call "
    "out injuries, rest/schedule spots, weather and line movement that the "
    "numbers model could be missing; be specific about which game and which "
    "side. Do not promise profits. Max 220 words. Use short bullets."
)


# --------------------------------------------------------------------------
def _post(url: str, body: dict, key: str = "", timeout: int = 60) -> dict | None:
    headers = {"Content-Type": "application/json", "User-Agent": C.USER_AGENT}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _chat(messages: list[dict], model: str, base: str, key: str,
          timeout: int = 60) -> str | None:
    data = _post(f"{base}/chat/completions",
                 dict(model=model, messages=messages, temperature=0.3,
                      max_tokens=520), key=key, timeout=timeout)
    if not data:
        return None
    try:
        return (data["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        return None


def _local_available() -> bool:
    if not C.LOCAL_LLM_URL:
        return False
    d = get_json_soft(f"{C.LOCAL_LLM_URL}/models", default=None, timeout=4, cache=False)
    return bool(d)


def _web_available() -> bool:
    return bool(C.OPENAI_API_KEY)


def providers() -> dict:
    """Report which engines are live (shown on the site)."""
    local = _local_available()
    web = _web_available()
    return dict(
        local=dict(enabled=bool(C.LOCAL_LLM_URL), ready=local,
                   model=C.LOCAL_LLM_MODEL, url=C.LOCAL_LLM_URL or None),
        web=dict(enabled=web, ready=web, model=C.OPENAI_MODEL if web else None,
                 base=C.OPENAI_BASE_URL if web else None),
        mode=("hybrid" if (local and web) else "local" if local
              else "web" if web else "heuristic"),
        checked=now_iso(),
    )


# --------------------------------------------------------------------------
def _context_block(league: str, games: list[dict], picks: list[dict],
                   props: list[dict], injuries: dict, news: list[dict]) -> str:
    lines = [f"LEAGUE: {league}", "", "GAMES (model vs market):"]
    pick_by_event = {}
    for p in picks:
        pick_by_event.setdefault(p["event_id"], []).append(p)
    for g in games[:18]:
        m = g.get("model") or {}
        mk = g.get("market") or {}
        gl = (f"- {_name(g)} | {g['away']['name']} @ {g['home']['name']} | model {m.get('away_score')}-"
              f"{m.get('home_score')} | total {m.get('total')} | spread "
              f"{mk.get('spread_home')} | market p(home) {mk.get('market_p_home')}")
        lines.append(gl)
        for p in pick_by_event.get(g["id"], [])[:2]:
            lines.append(f"    pick: {p['tier']} {p['market']} {p['side']} "
                         f"{p.get('line') or ''} edge {p['edge']:+.1%}")
    if props:
        lines.append("")
        lines.append("PLAYER PROP LEANS:")
        for p in props[:10]:
            lines.append(f"- {p['player']} {p['stat_label']} {p['line']} "
                         f"({p['side']}, proj {p.get('mean')}, n={p.get('n')})")
    if injuries:
        lines.append("")
        lines.append("INJURY REPORT (structured):")
        for tid, rows in list(injuries.items())[:10]:
            for r in rows[:3]:
                lines.append(f"- {r.get('player')} ({r.get('position')}) — {r.get('status')}"
                             f" {('· ' + r['comment'][:120]) if r.get('comment') else ''}")
    if news:
        lines.append("")
        lines.append("RECENT HEADLINES:")
        for a in news[:8]:
            lines.append(f"- {a.get('headline')}")
    return "\n".join(lines)


def league_brief(league: str, games: list[dict], picks: list[dict], props: list[dict],
                 injuries: dict | None = None, news: list[dict] | None = None) -> dict:
    """Hybrid briefing. Local model first, then web model, then heuristic."""
    injuries = injuries or {}
    news = news or []
    ctx = _context_block(league, games, picks, props, injuries, news)
    messages = [dict(role="system", content=SYSTEM),
                dict(role="user", content=ctx + "\n\nWrite the briefing.")]

    source = "heuristic"
    text = None
    if _local_available():
        text = _chat(messages, C.LOCAL_LLM_MODEL, C.LOCAL_LLM_URL, "")
        source = "local"
    if not text and _web_available():
        text = _chat(messages, C.OPENAI_MODEL, C.OPENAI_BASE_URL, C.OPENAI_API_KEY)
        source = "web"
    if not text:
        text = heuristic_brief(league, games, picks, props, injuries, news)
        source = "heuristic"

    return dict(league=league, source=source, text=text, generated=now_iso(),
                inputs=dict(games=len(games), picks=len(picks), props=len(props),
                            injuries=sum(len(v) for v in injuries.values()),
                            headlines=len(news)))


# --------------------------------------------------------------------------
def heuristic_brief(league: str, games: list[dict], picks: list[dict],
                    props: list[dict], injuries: dict, news: list[dict]) -> str:
    """Deterministic fallback so the site is never empty without an LLM."""
    out = []
    if not games:
        return f"No {league} games on today's board."
    top = picks[:3]
    if top:
        out.append(f"**Top of the board:** {len(games)} games modelled, "
                   f"{len(picks)} qualifying edges. Biggest model-vs-market gaps:")
        for p in top:
            out.append(f"- **{p['matchup']}** — {p['tier']} {p['market']} "
                       f"{p['side']} {('@ ' + str(p['line'])) if p.get('line') is not None else ''} "
                       f"(edge {p['edge']:+.1%}, conf {p['confidence']:.0f})")
    else:
        out.append(f"{len(games)} {league} games modelled today. No edge cleared "
                   f"the tier thresholds — the market is efficient here, which is "
                   f"the correct read, not a bug.")
    risky = [p for p in picks if p.get("flags")]
    if risky:
        out.append("")
        out.append("**Context flags:**")
        for p in risky[:4]:
            out.append(f"- {p['matchup']}: {', '.join(p['flags'])}")
    if props:
        p = props[0]
        out.append("")
        out.append(f"**Prop lean:** {p['player']} {p['stat_label']} "
                   f"{p['side']} {p['line']} (projected {p.get('mean')}, "
                   f"{p.get('n')} games of history).")
    if injuries:
        names = [r.get("player") for rows in injuries.values() for r in rows][:4]
        if names:
            out.append(f"**Injury watch:** {', '.join(n for n in names if n)}.")
    moved = [g for g in games if _moved(g)]
    if moved:
        out.append("")
        out.append("**Line movement:** " + "; ".join(
            f"{_name(g)} {g['market']['spread_home']:+g}" for g in moved[:4]))
    wx = [g for g in games if (g.get("weather") or {}).get("note")
          and g["weather"]["note"] != "clear"]
    if wx:
        out.append("")
        out.append("**Weather:** " + "; ".join(
            f"{_name(g)} {g['weather']['note']}" for g in wx[:4]))
    return "\n".join(out)


def _name(g: dict) -> str:
    return g.get("matchup") or g.get("short_name") or (
        f"{(g.get('away') or {}).get('abbr','')} @ {(g.get('home') or {}).get('abbr','')}".strip())


def _moved(g: dict) -> bool:
    mk = g.get("market") or {}
    sp, op = mk.get("spread_home"), mk.get("open_spread_home")
    t, ot = mk.get("total"), mk.get("open_total")
    try:
        if sp is not None and op is not None and abs(float(sp) - float(op)) >= 1.0:
            return True
        if t is not None and ot is not None and abs(float(t) - float(ot)) >= 1.0:
            return True
    except (TypeError, ValueError):
        return False
    return False
