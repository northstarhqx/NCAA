"""Central configuration: leagues, paths, model constants."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HIST = DATA / "history"
STATE = DATA / "state"
PICKS = DATA / "picks"
SIM = DATA / "sim"

for _d in (HIST, STATE, PICKS, SIM):
    _d.mkdir(parents=True, exist_ok=True)

SEASON_META_FILE = STATE / "season_meta.json"

# ESPN public endpoints (free, no key).
ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard"
ESPN_CORE = "https://sports.core.api.espn.com/v2/sports/{sport}/leagues/{league}"
ESPN_COMMON = "https://site.web.api.espn.com/apis/common/v3/sports/{path}"
ESPN_NEWS = "https://site.api.espn.com/apis/site/v2/sports/{path}/news"
ESPN_INJURIES = "https://site.api.espn.com/apis/site/v2/sports/{path}/injuries"

USER_AGENT = "Mozilla/5.0 (compatible; SignalDesk/1.0; +https://github.com)"

# League registry. `cold` = game is usually decided by more points (bigger
# intrinsic variance), `hfa` = prior home-field advantage in points.
LEAGUES: dict[str, dict] = {
    "NFL": dict(
        espn_path="football/nfl", sport="football", league="nfl",
        name="NFL", icon="🏈", groups=None, max_events=200,
        hfa=2.0, cold=13.5, spread_vol=13.5, total_vol=10.5,
        margin_sd=13.5, ties_possible=True,
    ),
    "NCAAF": dict(
        espn_path="football/college-football", sport="football", league="college-football",
        name="NCAA Football", icon="🏈", groups=None, max_events=400,
        # ESPN's college board caps events; we fan out over FBS + FCS groups.
        fanout_groups=[80, 81, 8],
        hfa=3.0, cold=16.0, spread_vol=16.0, total_vol=12.5,
        margin_sd=16.0, ties_possible=False,
    ),
    "NCAAB": dict(
        espn_path="basketball/mens-college-basketball", sport="basketball",
        league="mens-college-basketball",
        name="NCAA Men's Basketball", icon="🏀", groups=50, max_events=800,
        hfa=3.2, cold=10.8, spread_vol=10.8, total_vol=10.0,
        margin_sd=11.0, ties_possible=False,
    ),
    "NHL": dict(
        espn_path="hockey/nhl", sport="hockey", league="nhl",
        name="NHL", icon="🏒", groups=None, max_events=200,
        # NHL games are near coin-flips; a "margin" is mostly noise.
        hfa=0.25, cold=1.5, spread_vol=1.7, total_vol=1.5,
        margin_sd=1.6, ties_possible=False, puckline=True,
    ),
}

LEAGUE_ORDER = ["NFL", "NCAAF", "NCAAB", "NHL"]

# ---------------------------------------------------------------------------
# Model constants
# ---------------------------------------------------------------------------
ELO_START = {"NFL": 1500, "NCAAF": 1500, "NCAAB": 1500, "NHL": 1500}
ELO_K = {"NFL": 20.0, "NCAAF": 26.0, "NCAAB": 22.0, "NHL": 14.0}
# Elo -> point spread conversion (points of margin per Elo point).
ELO_TO_POINTS = {"NFL": 1 / 25.0, "NCAAF": 1 / 25.0, "NCAAB": 1 / 28.0, "NHL": 1 / 60.0}
# Season regression toward the mean (keeps early-season ratings honest).
ELO_REGRESS = {"NFL": 0.30, "NCAAF": 0.35, "NCAAB": 0.30, "NHL": 0.25}

SIMS_DEFAULT = 10000
SIMS_MAX = 20000

# Pick tiers by edge (model probability minus devigged market probability).
TIERS = [
    dict(key="S", label="S — Flagship", min_edge=0.055, min_conf=0.60, emoji="🔒"),
    dict(key="A", label="A — Strong", min_edge=0.038, min_conf=0.575, emoji="💎"),
    dict(key="B", label="B — Solid", min_edge=0.024, min_conf=0.55, emoji="✅"),
    dict(key="C", label="C — Lean", min_edge=0.012, min_conf=0.525, emoji="🎯"),
]

# No model gets to claim a 28% edge on a coin-flip market. The displayed edge
# is capped; anything above ~2x the cap is flagged as a "verify this" game.
MAX_EDGE = {"default": 0.12, "NCAAB": 0.10, "NCAAF": 0.10, "NHL": 0.11}
# Totals are the noisiest thing a ratings model estimates, so they get a
# tighter cap on the displayed edge.
MAX_EDGE_TOTAL = {"default": 0.075, "NCAAB": 0.065, "NCAAF": 0.065, "NHL": 0.07}

MAX_PICKS_PER_LEAGUE = 14
MAX_PICKS_PER_DAY = 32
MAX_PROPS_PER_LEAGUE = 6

# Optional AI research (fill a repo secret to switch on).
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
# Local model (Ollama / llama.cpp / LM Studio) — never required.
LOCAL_LLM_URL = os.environ.get("LOCAL_LLM_URL", "").strip().rstrip("/")
LOCAL_LLM_MODEL = os.environ.get("LOCAL_LLM_MODEL", "llama3.1")

SEASON_YEAR_OVERRIDE = os.environ.get("SEASON_YEAR", "").strip()
