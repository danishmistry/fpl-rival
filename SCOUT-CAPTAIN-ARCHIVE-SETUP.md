# Scout IQ: automatic captaincy archive and feedback

Prepared 24 December 2026. This package is ready to install; it has NOT been deployed and automatic collection has NOT started yet.

## What this adds

- Private, immutable snapshots in your existing Neon database, triggered hourly in the final 24 hours before the upcoming FPL deadline.
- Each snapshot saves the five-week plan, raw data used, receipt timestamps, source code and hashes, manager captain/vice history, reviewed inputs and the captain feedback available at capture time.
- Three choices per week: **live** (the current production choice), **current** (the existing form-heavy formula), and **season** (season-led with a smaller form adjustment capped at ±10%). The two experimental formulas run on the same planned starting eleven. They do not change transfers or live recommendations.
- **Rate this captain choice** under each week's pitch, with an opinion and reason including “What I have seen when watching”. Responses are collection-only, close at that gameweek's deadline, and appear under **Captain choices** on the review page. The information panel retains its Close button.
- An archive panel on the review page for manual capture, browsing and downloads.
- A Python script for capture, backup and actual-points comparisons. No ChatGPT or AI subscription needed.

The live next-gameweek captain still uses official FPL predicted points where available. Later weeks still use the existing formula. The season-led formula is only used privately in the archive. Historical vice-captain choices retain their existing smaller weight.

## 1. Install the files

Make a backup or commit your existing work first. Extract the ZIP and merge its contents into `C:\Users\danishmistry\fpl-rival-git`, keeping the folder structure. Replace matching files. Do NOT create nested `engine/engine` or `static/static` folders. Ensure the `.github` folder is copied too.

The package contains these full replacements/new files:

- `main.py`
- `engine/scout.py`, `engine/scout_feedback.py`, `engine/scout_archive.py`
- `static/index.html`, `static/scout-review.html`
- `scripts/scout_archive.py`, `scripts/test_scout_archive.py`
- `.github/workflows/scout-archive.yml`
- this setup guide

Keep your existing adapters, free-transfer calculation, store module, requirements and other project files. This is an update package, not a standalone copy of the whole project.

In PowerShell from the project folder:

```powershell
python scripts/test_scout_archive.py
python -m py_compile main.py engine/scout.py engine/scout_feedback.py engine/scout_archive.py
```

The first command runs five offline checks using a temporary SQLite database; it does not access Neon or change your real data.

Then commit and push when you are ready to deploy:

```powershell
git add main.py engine/scout.py engine/scout_feedback.py engine/scout_archive.py static/index.html static/scout-review.html scripts/scout_archive.py scripts/test_scout_archive.py .github/workflows/scout-archive.yml SCOUT-CAPTAIN-ARCHIVE-SETUP.md
git commit -m "Archive pre-deadline captain experiments and collect captain feedback"
git push origin main
```

If Render auto-deploy is enabled, pushing triggers deployment. Wait for it to finish before enabling/testing the workflow. Nothing needs to be exported and redeployed for subsequent snapshots or feedback.

## 2. Confirm Render storage and access

The app must already have:

- `SCOUT_DATABASE_URL` or `DATABASE_URL`: your Neon PostgreSQL connection string.
- `SCOUT_ADMIN_TOKEN`: your existing publisher key, at least 32 characters.
- The existing PostgreSQL dependency from `requirements-scout-publishing.txt` installed by your Render build.

No new database secret or paid scheduler service is required by this implementation. Existing provider usage/storage limits still apply. Tables are created on first use. Do not put your connection string or publisher key in source files or commit them to Git.

Open `https://fpl-rival.onrender.com/static/scout-review.html`, enter your publisher key and find **Pre-deadline captain archive**. Use team ID **1002397** and click **Capture now**. This may take a minute. A successful result adds a downloadable snapshot. “This hour’s snapshot already exists” is also a successful check.

Capture now works outside the scheduled 24-hour window, but never after the deadline. If your last published squad was a Free Hit squad, capture refuses it because it cannot establish your permanent team safely.

## 3. Set up automatic captures on GitHub

In the repository, open **Settings → Secrets and variables → Actions**.

Create these **repository secrets**:

| Name | Value |
| --- | --- |
| `FPL_RIVAL_URL` | `https://fpl-rival.onrender.com` |
| `SCOUT_ADMIN_TOKEN` | The same publisher key as Render |

Under **Variables**, add `FPL_ENTRY_ID` with `1002397`. Change it if you want to track another team. The scheduled job captures this one team, not every visitor.

Then open **Actions → Capture Scout IQ before deadline → Run workflow**. Select `force` for the first test if you are more than 24 hours from the deadline. This only bypasses the capture window, not the deadline check.

Confirm that the run is green and the review page shows a snapshot. The workflow must be on your repository's default branch. It runs at minute 17 each hour; the app skips hours outside the final 24-hour window. No weekly deadline entry is required.

GitHub schedules can be delayed, and public-repository schedules can be disabled after 60 days without repository activity. Check Actions and the review page before each deadline. Enable failure notifications for your own GitHub account. If necessary, use Capture now or Run workflow. The archive records the real capture time, not an assumed exact-deadline time.

Official documentation:
- https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
- https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows

## 4. Use the scripts without ChatGPT

The client only needs Python 3.10 or later and an internet connection. Run from your project directory. Set credentials in this PowerShell session without putting the key in command history:

```powershell
$env:FPL_RIVAL_URL = "https://fpl-rival.onrender.com"
$archiveKey = Read-Host "Publisher key" -AsSecureString
$env:SCOUT_ADMIN_TOKEN = [System.Net.NetworkCredential]::new("", $archiveKey).Password
```

Useful commands:

```powershell
# Capture now, including outside the final 24 hours
python scripts/scout_archive.py capture --entry 1002397 --force

# List all saved snapshots
python scripts/scout_archive.py list --entry 1002397

# Back up every snapshot for this team to a local folder
python scripts/scout_archive.py export-all --entry 1002397 --out scout-archives

# Compare completed gameweeks, using one latest pre-deadline snapshot per gameweek
python scripts/scout_archive.py score-all --entry 1002397 --out scout-archives

# Inspect all five forecast weeks from one specific snapshot
python scripts/scout_archive.py score --file "scout-archives\PASTE-SNAPSHOT-ID.json" --out scout-archives

# Remove the key from this shell when finished
Remove-Item Env:SCOUT_ADMIN_TOKEN
Remove-Variable archiveKey
```

Scoring downloaded files does not require the publisher key; it uses public FPL results. `score-all` creates `scout-archives/captain-comparison.csv`, which opens in Excel. Re-run after new gameweeks finish. A single-snapshot score creates a separate CSV named after that snapshot.

Keep the `scout-archives` folder private and backed up. Do not commit it to a public Git repository. Add `scout-archives/` to your `.gitignore`. The database does not automatically delete snapshots; monitor Neon storage and back up monthly. The client skips downloads already present locally.

To use a scheduler other than GitHub, schedule `python scripts/scout_archive.py capture --entry 1002397` hourly with the same environment variables. The computer/server must be running. On Windows this can be a Task Scheduler task; GitHub avoids relying on your PC being on.

## 5. Read the comparison fairly

The CSV shows actual and model captain/vice, actual extra captain points, model extra captain points, the difference and a hypothetical team total.

- **Extra captain points** means the bonus above ordinary player points: one extra copy normally, two extra copies with Triple Captain. This is the change that affects your team total.
- Vice-captain points take over only if the captain plays zero minutes. A short appearance still counts as playing. If both miss out, the bonus is zero.
- Team totals use official gameweek points before transfer costs. The CSV includes transfer cost separately; applying the same cost to both leaves the captain difference unchanged.
- The comparison requires both model captain and vice to have been in your original starting eleven. It reverses published automatic substitutions to reconstruct that eleven. Otherwise the row is marked non-comparable and hypothetical points are left blank.
- The public FPL API only reveals the last published squad. It cannot see your private upcoming picks/transfers. A hypothetical transfer in Scout's plan may therefore make a captain-only comparison non-comparable. No alternative captain is selected retrospectively to fill that gap.
- `score-all` picks the last successfully captured snapshot **before** each gameweek's deadline, without looking at outcomes. It evaluates the first week of that forecast. Do not add multiple snapshots of the same week together.
- Single-snapshot exports include horizons 1–5. Compare like horizons when assessing longer-range forecasts. A five-week-ahead forecast is not a fresh forecast made just before that later deadline.
- Judge approaches over a useful sample, not one good haul. Counts of comparable weeks may differ. Compare the shared set of comparable weeks before claiming one approach wins.
- Choices and inputs are frozen. Results can receive FPL corrections: the script requires official points to reconcile and can be rerun later.
- Old-season results may disappear from the public FPL endpoints. Export and keep the result CSVs during the season, especially before the season resets.

## 6. Captain eye-test feedback

Readers expand **Rate this captain choice** under a weekly pitch. They choose sensible / not sure / disagree and a main reason. Watching the player is one of the reasons; this is an opinion about the decision before the deadline, not a post-match performance rating.

The review page's **Captain choices** filter shows the submissions in one place. Each target records the captain, vice, gameweek, entry and starting eleven. Changes to those choices create a separate target. One browser can update its response until the deadline. Snapshots retain the feedback that existed at their capture time even if the browser later changes its answer.

This data is not read by the recommendation model. A later experiment could test whether pre-deadline opinions help identify playing-time or fixture concerns. Keep that as a separate prospective experiment; anonymous browser votes are not verified people and should not automatically override numerical predictions. Snapshots do not contain browser identifiers.

## 7. Troubleshooting and maintenance

- **401:** publisher key missing/wrong. Use the same key in Render, GitHub and the review page.
- **503 or capture failure:** check Render logs, Neon connectivity and the PostgreSQL dependency. Failed or incomplete input fetches do not create a partial snapshot. Retry; the next scheduled hour also retries.
- **Deadline passed/changed:** rejected intentionally. No way to backfill a genuine pre-deadline snapshot after the event. Wait for the next available gameweek.
- **Outside final 24 hours:** normal skipped run; use force only for a manual early capture.
- **No snapshot despite a green job:** check its output for `skipped`, then verify the chosen team ID and next deadline.
- **No CSV rows:** the archived gameweeks have not finished yet, or no JSON backups are in the output folder.
- **Result reconciliation failure:** FPL may be updating points. Retry later.
- **App/connection changes:** update the GitHub secret for the URL or key; do not put secrets in the workflow file.
- To stop collection, disable the GitHub workflow. Existing snapshots and live recommendations remain intact.

Local validation covered immutable storage, deadline checks, input failures, authentication, feedback freezing, cap bounds, vice/Triple Captain handling, default recommendation equivalence and frontend regressions. The package has not been tested against your live Neon database or deployed Render service; the manual capture above is the installation check.
