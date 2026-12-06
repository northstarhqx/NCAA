# Getting this live on your own GitHub — step by step

This is the boring part, so it is spelled out literally. Pick **one** of the three upload
routes below (A is easiest on a phone-free browser-only setup, B is easiest on a laptop).
Everything after the upload is identical.

---

## Before you start (2 minutes)

1. **A GitHub account** — free, sign up at github.com if needed.
2. **A public repository.** GitHub Pages on a *private* repo requires a paid plan; on a
   **public** repo everything here is free. Your files contain no secrets, so public is fine.
3. That's it. No server, no domain, no credit card.

The site will live at:

```
https://<your-username>.github.io/<your-repo-name>/
```

---

## Route A — upload in the browser (no terminal at all)

This is the most reliable way if you have never used git.

1. On GitHub, click the **+** in the top-right → **New repository**.
2. Fill in:
   - **Repository name:** `signalddesk` (any name works)
   - **Visibility:** **Public**
   - **Do not** tick "Add a README file" (you're bringing your own files).
3. Click **Create repository**. You'll land on an empty repo page with setup commands —
   ignore them.
4. Download **`SignalDesk-starter.zip`** from this workspace and **unzip it** on your computer.
   You should see a folder containing `engine`, `web`, `data`, `scripts`, `.github`,
   `README.md`, `requirements.txt` and so on.
5. On the empty repo page click **uploading an existing file**
   (link text: *"uploading an existing file"*), or go to
   `https://github.com/<you>/<repo>/upload/main`.
6. **Drag the entire contents of the unzipped folder** (not the folder itself) into the
   browser window — `engine`, `web`, `data`, `scripts`, `.github`, the `.md` files, etc.
   > ⚠️ Browsers hide dotfolders like `.github`. See *"If `.github` didn't upload"* below —
   > this is the one gotcha that stops the automation from running.
7. Scroll down, click **Commit changes**.

### If `.github` didn't upload (very common)

The daily job lives in `.github/workflows/daily.yml`. If your repo has no `.github` folder,
create it by hand — it takes 60 seconds:

1. In your repo click **Add file → Create new file**.
2. In the filename box type exactly:
   `.github/workflows/daily.yml`
   (typing the slashes automatically creates the folders)
3. Paste the contents of `daily.yml` from the unzipped folder.
4. **Commit changes**. Repeat for `ci.yml` in the same folder if you want the test workflow.

---

## Route B — GitHub Desktop (easy on a laptop)

1. Install **GitHub Desktop**, sign in.
2. **File → New repository…**, name it `signalddesk`, choose a local folder, **Create**.
3. Open that folder on your disk, and **copy every file from the unzipped folder into it**.
4. GitHub Desktop now lists all the files on the left. Type a summary (`first commit`) and
   click **Commit to main**, then **Publish repository** (untick "Keep this code private").
5. `.github` is copied along with everything else, so nothing is missing.

---

## Route C — command line

```bash
# 1. create an EMPTY public repo named signalddesk on github.com first, then:
cd path/to/unzipped/SignalDesk-starter      # the folder with engine/ web/ data/
git init -b main
git add -A
git commit -m "SignalDesk: free daily model board"
git remote add origin https://github.com/<your-username>/signalddesk.git
git push -u origin main
```

If git asks for a password, paste a **Personal Access Token**
(GitHub → Settings → Developer settings → Tokens (classic) → Generate new token → tick
`repo`) instead of your account password.

---

## Turn the automation on (do these two settings, in this order)

### 1. Let the robot commit its own data

The daily job has to write the day's results back into the repo. New repos block that by
default, and the run will fail with a `403` if you skip this.

> Repo → **Settings** → **Actions** → **General** → scroll to **Workflow permissions**
> → select **Read and write permissions** → **Save**.

### 2. Publish the site

> Repo → **Settings** → **Pages** → **Build and deployment**
> → **Source: GitHub Actions** (not "Deploy from a branch").

That's the whole configuration.

---

## Run it once

> Repo → **Actions** tab → left sidebar **Daily board** → **Run workflow** → **Run workflow**.

Give it 3–6 minutes. You'll see two green ticks: `build` then `deploy`.
The **deploy** step prints your URL — it's also shown at the top of the Pages settings:

```
https://<your-username>.github.io/<your-repo>/
```

The board is now live and rebuilds itself **twice a day, every day** (13:05 and 23:05 UTC).
Nothing else to do, ever — no server to keep alive.

### First 24 hours

- **Day 1:** board with today's games and picks. The *Results* page says "no graded picks yet".
- **Day 2:** overnight games get graded automatically, then the calibration layer produces
  its first real numbers. The Results section starts filling in.
- **Week 2+:** the track record and the per-league bias/slope corrections have enough data
  to matter. That is the model "training itself".

---

## Verify you did it right

**In your browser:** open the Pages URL. You should see the dark board with headline stats
and S/A/B/C cards.

**From a terminal (optional but definitive):**

```bash
python scripts/check_live.py --url https://<your-username>.github.io/<your-repo>/
```

It fetches your deployed site and confirms the data file, the league blocks and the pick
count are all present, so you know the pipeline really published something.

**In the repo:** `data/picks/<today>.json` should exist, and after the first grading run
`data/history/<yesterday>.json` appears. Those files are the proof the loop is running.

---

## Troubleshooting

| Symptom | Cause & fix |
|---|---|
| Actions tab shows nothing | The workflow file isn't on the default branch. Check the repo has `.github/workflows/daily.yml` (Route A, step 7). |
| Run fails: `403` / `Permission denied` | Workflow permissions are read-only → see **Turn the automation on, step 1**. |
| Run fails at `deploy`: "Pages is not enabled" | Set Pages source to **GitHub Actions** → see step 2. |
| Run succeeds but the URL is a 404 | Deployment takes a minute or two on the very first run. Also make sure the URL ends with the repo name and a trailing slash. |
| Schedule never fires | GitHub's cron only runs on the **default branch**, and can be delayed 5–20 minutes under load. Use **Run workflow** to test immediately. |
| `python -m engine.run` fails locally with `ModuleNotFoundError: numpy` | `pip install -r requirements.txt` (or run `scripts/run_local.sh`, which does it for you). |
| No picks for a league | That league has no games that day (normal — college football is Mon/Thu/Sat; the NFL isn't every day). |
| Everything shows "watch only" | Working as intended: the model refused to claim an edge because it disagreed with the market too much. |
| Repo feels heavy | `data/` grows ~0.25 MB/day. Run `python scripts/prune.py --keep 120` occasionally and commit. |

---

## Changing things later (all optional)

Everything is plain files, no framework:

- **Leagues, tier thresholds, edge caps, sim count** → `engine/config.py`
- **The look of the site** → `web/index.html` (one file, edit and commit — the next run
  republishes it)
- **Turn on the AI research layer** → add a repo secret `OPENAI_API_KEY`, or a repo
  **variable** `LOCAL_LLM_URL` if you run a model on your own machine
  (Settings → Secrets and variables → Actions). The site works fine without either.
- **Run it on your own laptop any time** → `./scripts/run_local.sh`, then open
  `web/preview.html` (a single self-contained file that works offline).

Still stuck at a specific step? Tell me which step number and what you see on screen, and
I'll walk you through that exact screen.
