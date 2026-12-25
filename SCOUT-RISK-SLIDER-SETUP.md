# Scout IQ differential preference

One slider: Cautious / Balanced / Adventurous. Balanced is the default on page load and preserves the standard Scout transfer ranking. Cautious favours more commonly owned players among suitable transfers; Adventurous favours less-owned alternatives. Existing fitness, recent minutes, sample, budget, club, position and improvement requirements still apply. The slider does not make low ownership a promise of higher points, and it may leave recommendations unchanged.

## Install

Copy the ZIP contents into the repository, preserving folders:

- main.py
- engine/scout.py
- engine/scout_risk.py (new)
- engine/scout_compare.py
- static/index.html
- static/scout-compare.js
- SCOUT-RISK-SLIDER-SETUP.md

The comparison and selector files include the preceding fixes. No database changes, secrets, dependencies or workflow changes are required. Deploy these files together.

```powershell
git add main.py engine/scout.py engine/scout_risk.py engine/scout_compare.py static/index.html static/scout-compare.js SCOUT-RISK-SLIDER-SETUP.md
git commit -m "Add Scout-only differential risk slider"
git push origin main
```

After Render finishes, hard-refresh and select Refresh League.

## Ownership and scope

The selected mini-league supplies ownership from the latest published gameweek, excluding your team. The server requires complete rival squads. It reads at most five standings pages and 250 members, with a time limit and existing bounded picks-fetch concurrency. Large leagues, missing membership, missing picks, timeouts or unavailable data use global FPL ownership instead. The UI identifies the source. Missing global ownership is neutral, not zero ownership.

Balanced does not need an ownership fetch. Other preferences influence selection among competitive, valid transfers in Scout's existing researched player pool. They do not alter raw points estimates or the captaincy rules. Captain choices can change if the recommended squad changes. No live recommendations are changed until you deploy this package.

The API accepts `risk=0`, `risk=1` or `risk=2`, and optional `league_id`. Invalid values are rejected. Requests without these parameters retain Balanced behaviour, including existing archive calls.

Only Scout is requested when the slider is released or changed with the keyboard. No league dashboard, rival predictions, news or H2H refresh is triggered by the slider. The own-team Scout scenario will use the newly selected Scout plan when H2H is subsequently rendered; the rival model remains unchanged.

The comparison's Scout card updates to the new recommendation. Your editable comparison squad, starting eleven, captain, vice-captain, budget settings and Undo history stay as you set them for the same team, upcoming gameweek and published squad. Use Reset or change the starting point when you intentionally want the new Scout plan copied into Your plan.

A failed risk request keeps the previous plan and restores its slider setting. Rapid changes cannot let an older response overwrite the newest selection. The preference is session-only; a full browser reload defaults to Balanced.

## Verification

Automated checks covered Balanced parity, ownership fallback and missing values, excluding the viewer from league ownership, cautious/adventurous ranking, legal squads and budgets, one slider, Scout-only requests, rapid responses, failed requests and comparison preservation. Existing Scout, weekly UI, H2H and comparison interaction checks passed. DOM interaction tests are not a substitute for checking visual layout on your phone.
