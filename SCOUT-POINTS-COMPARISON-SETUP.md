## Comparison action audit

Compatible data refreshes now preserve your trial squad, lineup, captaincy, undo history and budget settings. This covers Refresh League, Refresh plan, league/target-week reloads and turning Scout IQ off/on while the team, upcoming gameweek and published squad are unchanged. Updated estimates and prices still load; manual budget inputs are retained. A different team, upcoming gameweek, published squad or incompatible player catalogue resets the plan with a visible message. Full browser reloads and closing the page still clear the in-memory trial.

Undo clears pending player/replacement selections. Choosing an already assigned captain role or the same starting point makes no change and adds no misleading Undo step. The automatic-selection button explicitly says it changes both lineup and captains. Reset and changing Start from intentionally restore the selected source lineup; Undo can reverse these actions. Selecting the existing vice as captain swaps their roles. Selling or benching a captain transfers the role to the incoming player.

Search, outgoing-player selection, budget/free-transfer/selling-price edits, opening or closing panels, tabs, five-week pitch navigation, rejected transfers/swaps and the deadline lock preserve the current lineup. Live recommendations and scoring are unchanged.

## Preserve choices after transfers

Trial transfers now preserve your starting XI, captain and vice-captain. The replacement takes the outgoing player’s place and any captain role they held. Auto-pick lineup and captains remains an explicit option. Undo restores the exact previous lineup and roles. This package also includes the earlier published-lineup and Scout-plan fixes. Deploy all three code files together.

## Scout plan captaincy correction

The Scout IQ comparison card and Start from Scout IQ now retain the actual upcoming Scout starting XI, captain and vice-captain. The no-changes baseline fix is also included. Deploy all three code files together, then refresh League. No scoring or recommendation engine change is included.

## Published lineup correction

This update fixes the no-changes baseline, which previously selected a new lineup and captain automatically. Replace engine/scout_compare.py, static/scout-compare.js and static/index.html together. No changes now retains the published captain and vice-captain and uses that captain’s estimated points for the bonus. Resetting Your plan to My published squad restores those same choices. The Scout IQ recommendation engine is unchanged.

# Scout IQ: compare upcoming-gameweek options

This UI update is ready to install on top of the points-comparison feature. It has not been deployed to your Render service.

It adds separate Scout IQ / Compare your options tabs, visible replacement-search results, improved spacing and a tap-to-swap pitch with captain controls.

## Files to copy

Merge the ZIP contents into your existing `fpl-rival-git` project, keeping the folders:

- `engine/scout_compare.py` — replace inside `engine`; adds full names and club names for search.
- `static/index.html` — replace the page inside `static`.
- `static/scout-compare.js` — replace inside `static`.
- This setup guide can stay in the project root.

The page retains the latest deadline display, loading messages and news sorting. Keep your existing main.py, captain archive and other project files. No new packages, database tables, GitHub secrets or scheduled jobs are needed.

## Deploy

Run in PowerShell from your existing project folder:

```powershell
cd C:\Users\danishmistry\fpl-rival-git
python -m py_compile engine/scout_compare.py

git add engine/scout_compare.py static/index.html static/scout-compare.js SCOUT-POINTS-COMPARISON-SETUP.md
git commit -m "Add comparison tab, visible search and interactive lineup pitch"
git push origin main
```

Wait for Render to finish deploying, then refresh the website with Ctrl + Shift + R. If the comparison says it could not load, confirm all three updated files were committed and that the previous points-comparison backend deployment succeeded. The existing recommendations continue to work if the optional comparison inputs fail to load.

## Use it

Enable Scout IQ Pro, then choose **Compare your options** beside the **Scout IQ** tab. The normal five-gameweek recommendations remain in the Scout IQ tab. Switching tabs keeps your trial changes. The comparison contains:

1. **No changes** preserves your latest published starting eleven, captain and vice-captain. Private changes made since the last deadline are not visible; use Your plan to enter them.
2. **Scout IQ plan** uses the transfers recommended for the upcoming gameweek only.
3. **Your plan** starts from either your published squad or the Scout IQ squad. Use **Start from** to choose.

Select a player to sell, search for a replacement by name or club, tap a visible result and click **Try transfer**. Matching results appear immediately below the search field. If none match, the message explains which position is being searched; choose a different outgoing player if needed. The replacement must be in the same position. The editor checks the budget, duplicate players, squad composition and the three-per-club limit. Unavailable-to-buy players are omitted. Injury concerns are shown separately.

The cards show estimated points, the difference versus no transfers, the number of transfers, points hits, captain/vice and estimated money left. You can expand each card to see its starting eleven.

Expand **Choose your starters and captain** to see all 15 players as blocks: 11 on the pitch and four substitutes beneath it. Tap a starter, then a substitute to swap them, or start by tapping a substitute. Only legal formations are accepted. Tap a starter and choose **Make captain** or **Make vice-captain**. Choosing the current vice as captain swaps their roles. The Close button dismisses the player actions. This works with taps/clicks and keyboard buttons; dragging is not required. **Auto-pick lineup and captains** restores the automatic lineup. Transfers preserve all unaffected lineup and captain choices. The incoming player takes the sold player’s starting/bench place and inherits their captain or vice role if applicable.

**Undo plan change** reverses squad/lineup changes. **Reset this plan** restores the selected starting squad. Changing the starting point resets your trial changes. Bank and selling-price corrections apply to all scenarios and are kept when resetting a plan.

Trial changes survive switching the five-gameweek tabs but reset when you refresh League, reload the page or load a different team. The comparison remains explicitly labelled with the upcoming gameweek even when viewing a later Scout tab. It is a local preview: nothing is sent to FPL, and no transfer is actually made.

## How the comparison stays fair

No changes and Your plan (when starting from My published squad) preserve the published lineup and captain roles. Scout IQ’s transfer scenario and its starting point preserve the upcoming Scout IQ lineup, captain and vice-captain. Only the automatic-lineup button uses these selection rules: prefer players not flagged out, then use the highest FPL next-gameweek point estimates in a legal starting eleven. The highest-estimated outfield player is captain and the next is vice. If there are too few available players for a legal eleven, the editor uses the remaining squad and flags availability concerns.

**This comparison evaluates the actual upcoming Scout IQ lineup and captaincy.** It uses FPL next-gameweek estimates to calculate points for that lineup. It does not replace or change the five-week recommendations, captain experiments, archived snapshots or H2H scenario.

Estimated total = starting-eleven points + one extra copy of captain points − transfer hits. Bench points, automatic substitutions, vice-captain fallback and chips are not simulated. A zero or negative estimate is a real value. Missing estimates are shown as unavailable; Scout ratings are never substituted for points.

Transfer hits are calculated from the final trial squad versus the original published squad. Inherited Scout moves count. For example, three Scout transfers plus one extra transfer with three free transfers costs four points. Replacing a suggested incoming player with a different choice changes the hypothetical final plan; it does not assume you already made both purchases in FPL. Reverting a trial transfer removes it from the count.

## Check the money and free transfers

Public FPL data does not expose your private upcoming picks or exact selling prices. The starting squad and bank are from your last published gameweek. If you've already made transfers, recreate the full intended plan from that published squad, including those moves.

Expand **Check bank, free transfers and selling prices** to correct the figures. Free transfers mean the allowance before all moves in the plan, not the remaining allowance after you've already made some. Bank should likewise describe the starting published squad before those moves. If you only know your current bank after transfers, work backwards using their real costs/proceeds before entering it.

Selling prices initially use current market prices, which may overstate what FPL will pay you. Enter the actual selling prices from FPL. These corrections apply equally to all three cards. Over-budget plans are marked unavailable. Budget checks remain provisional until you verify these inputs in FPL.

No chip is assumed. If you intend to use Wildcard, Free Hit, Bench Boost or Triple Captain, the normal transfer-hit and points comparisons will not represent that chip's effects.

## Before sharing

After deployment, try both tabs and starting points, search for a defender after choosing a defender to sell, try a transfer and Undo, then swap players on the pitch, change captain and correct a bank amount. Check the layout on your phone. At the deadline the trial editor locks and asks you to refresh for the next gameweek.

Local validation passed for backend payloads, original-input preservation, points arithmetic, missing/zero estimates, budget rules, club and position limits, inherited transfer hits, captain changes, undo, visible player/club search, keyboard tab navigation, tap-to-swap pitch interactions, illegal swaps and tab persistence. Existing Scout, archive and H2H regression checks also passed. Browser-engine visual testing was unavailable in this workspace; interaction checks used a DOM implementation, so a real phone layout check is still recommended.
