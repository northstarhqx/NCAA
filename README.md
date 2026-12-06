# SignalDesk — a free, self-updating sports model & pick board

Every day, automatically: simulate every **NFL**, **NCAAF**, **NCAAB** and **NHL** game,
compare the model against the betting market, publish a tiered board of picks and player
props, then **grade yesterday's picks and recalibrate itself**.

It runs for **$0**: static site on GitHub Pages, daily job on GitHub Actions, data from
free public endpoints. No API keys required, no server, no database.

---

## Quick start (10 minutes, all free)

```bash
git clone https://github.com/<you>/<repo>.git
cd <repo>
pip install -r requirements.txt

python scripts/selftest.py       # sanity-check the maths
python -m engine.run --sims 4000 # build today's board into web/
open web/preview.html            # single self-contained file, works offline
```

Then push and turn on publishing:

1. **Settings → Pages → Build and deployment → Source: “GitHub Actions”.**
2. **Actions → “Daily board” → Run workflow** (or just wait for 13:05 UTC).
3. Your site appears at `https://<you>.github.io/<repo>/`.

That's it. The Action commits `data/` back to the repo, so the model keeps its state
(ratings, calibration, grading history) between runs — the repo *is* the database.

### Optional: switch on the AI research layer

Nothing here is required. With no configuration you get a deterministic briefing built
from injuries, line movement and headlines.

| What you want | What to set |
|---|---|
| **Local model** (Ollama on your machine) | `LOCAL_LLM_URL=http://localhost:11434/v1`, `LOCAL_LLM_MODEL=llama3.1` |
| **Web model, excess research** | repo secret `OPENAI_API_KEY` (+ optional vars `OPENAI_BASE_URL`, `OPENAI_MODEL`) |
| Both | set both — the local model runs first, the web model is the fallback |

`scripts/ollama_setup.sh` installs Ollama and pulls a small model if you want the local
side working in one command. Any OpenAI-compatible endpoint works, so Groq, Together,
OpenRouter, LM Studio or a llama.cpp server all fit — including free tiers.

> **Important:** the AI never produces the probabilities. Numbers come from the model;
> the LLM only writes the human-readable research briefing (injuries, rest, weather,
> narratives) and can therefore never fabricate an edge.

---

## What the board actually is

**Per game**

- Ratings: Elo (margin-aware, home-field adjusted) **+** recency-weighted points-for/against,
  shrunk toward the mean by sample size.
- Market prior: the model's number is blended with the book's number. The line is
  information, not the enemy. Early in a season, or in college sports, the market gets
  most of the weight.
- Simulation: 10,000 Monte Carlo trials per game. Football and basketball use a
  correlated margin/total draw; hockey uses a Poisson goal process with overtime and
  shootouts so ties and puck lines are right.
- Weather: Open-Meteo forecast for outdoor football, converted into a total adjustment.
- A **σ gate**: if the raw model disagrees with the book by more than ~1 standard
  deviation, the game is marked *watch only* instead of being sold as a huge edge —
  because a big disagreement is usually the model being wrong.

**Per pick**

| Tier | Meaning |
|---|---|
| **S** 🔒 | Flagship — largest edge + best stability |
| **A** 💎 | Strong |
| **B** ✅ | Solid |
| **C** 🎯 | Lean |

Each pick carries the model probability, the de-vigged market probability, the edge,
a confidence score (0–100), the price, a Kelly fraction and a one-line rationale.
**Player props** come from each player's own game log (recency-weighted mean + σ,
venue factor), not from team ratings — because team strength tells you nothing about
whether a receiver goes over 54.5 yards.

**The learning loop**

The next morning, every pick is graded against the final score (spread, moneyline,
total, and player props matched by event id). Those results:

1. update the Elo and point ratings,
2. refit a per-league calibration: **bias** (how many points the model is over/under on
   home margin), **slope** (whether it is too timid or too bold), **residual σ** (whether
   it is too confident),
3. adjust the blend weight toward the market.

You can see the model's own report card on the site under *Ratings*.

---

## Honest expectations (read this)

- **This is not a money printer, and no free model is.** A public-data ratings model does
  not beat a sharp closing line. The included walk-forward backtester shows exactly that:

  ```bash
  python scripts/backtest.py --league all --days 60
  # NFL  straight-up ~59%, vs the number ~46-50%
  # NCAAB straight-up ~68%, vs the number ~50%
  ```

  That is the correct, healthy result. Real edge in betting comes from *information* the
  market has not priced yet (late injuries, weather, backup QBs, motivation, travel) and
  from discipline — not from fitting scores better.
- **Lines are snapshots.** They come from ESPN's public odds feed and are not live. Always
  confirm at your book before acting.
- **College slates are loud.** November/December NCAAB is full of buy games with 30-point
  spreads; the model knows this and marks them watch-only, but expect fewer picks there.
- **Props have no published juice** in the free feed, so props are priced at a flat −115
  and ranked by confidence. Treat them as leans, not prices.
- **Early season is weak.** With no cross-season prior, ratings start flat. The
  calibration layer fixes the systematic part; the rest arrives with games.

If you take nothing else from this: **if the board ever shows a 25% edge, the page is
wrong, not the book.** Every edge is capped (`config.MAX_EDGE`) precisely so that can't
happen silently.

---

## Project layout

```
engine/
  config.py     leagues, tiers, edge caps, model constants
  util.py       HTTP + cache, odds maths (devig, Kelly), dates
  fetch.py      ESPN scoreboards, odds, props, injuries, player logs, news
  history.py    persistent rolling results digest (incremental, cheap)
  models.py     Elo + point ratings, market prior, σ gate, calibration refit
  simulate.py   Monte Carlo (incl. Poisson hockey), prop quantiles
  picks.py      model-vs-market blending, edge caps, tiering, rationale
  props.py      player prop pipeline
  weather.py    Open-Meteo (free) venue forecasts
  grade.py      grading every market + performance summary
  ai.py         hybrid local → web → heuristic briefing
  report.py     builds web/data.json, web/data.js, web/preview.html
  run.py        the daily pipeline
web/            index.html (the whole site — no build step, no framework)
scripts/        selftest.py, backtest.py, run_local.sh, ollama_setup.sh
data/state/     ratings, calibration, results digest  ← committed, this is the memory
data/picks/     one JSON per day
data/history/   graded results per day
```

### Daily pipeline

```
python -m engine.run
  0  grade pending picks → refit calibration
  1  refresh results digest (incremental)
  2  update ratings with new finals
  3  fetch today's slate + odds + props + injuries + news + weather
  4  simulate every game
  5  build tiered picks and props
  6  AI briefings (local → web → heuristic)
  …  write data/picks/<date>.json → rebuild web/
```

Useful flags: `--date YYYY-MM-DD`, `--sims N`, `--no-props`, `--no-ai`.

---

## Cost

| Piece | Cost |
|---|---|
| GitHub Pages | free |
| GitHub Actions (public repo) | free (2 runs/day ≈ a few minutes) |
| ESPN public endpoints | free, no key |
| Open-Meteo | free, no key |
| Local LLM | free |
| Web LLM | optional, your own key/free tier |

Compute per run: ~10,000 sims × ~60 games ≈ seconds with numpy. The HTTP cache and the
incremental digest keep a full run to a few dozen requests.

---

## Legal / responsible use

- Data belongs to its providers; this project reads public, unauthenticated endpoints for
  personal/research use. Respect their terms and don't hammer them.
- Betting is gambling. **18+**. Odds move. Nothing here is financial or betting advice, and
  the author accepts no liability for decisions made from it.
- Some jurisdictions restrict betting content. Check yours.

## Housekeeping

`data/` grows by roughly a quarter of a megabyte a day. Keep the repo tidy with:

```bash
python scripts/prune.py --keep 120   # keep 4 months of picks + graded history
```

Ratings and calibration files are never pruned — they are the model's memory.

## Extending it

- **New leagues** (NBA, WNBA, MLB, soccer): add an entry to `LEAGUES` in
  `engine/config.py` with the ESPN path and sensible `margin_sd` / `total_vol`, then add it
  to `LEAGUE_ORDER`. The pipeline, site and grading all follow automatically.
- **Sharper numbers**: feed real closing lines into `data/state` and let
  `models.refit_calibration` fit against them — the σ gate then becomes a true CLV filter.
- **Better props**: swap the flat −115 assumption for a real prop price feed and the Kelly
  sizing becomes exact.
- **Notification**: add a step to the workflow that posts the S-tier picks to a Discord or
  Telegram webhook (a repo secret, no cost).

MIT licensed — fork it, change the leagues, change the thresholds, make it yours.
