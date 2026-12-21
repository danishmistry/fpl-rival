from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
import asyncio

from adapters.fpl import FPLAdapter
from engine.free_transfers import calc_free_transfers
from engine.predictor import predict_moves
from engine.profiler import profile_manager
from engine.lineup import predict_lineup

app = FastAPI(title="FPL Rival Engine MVP")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://fpl-rival.onrender.com"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

fpl = FPLAdapter()

from collections import OrderedDict

_PICKS_CACHE: OrderedDict[tuple[int, int], dict] = OrderedDict()
_PICKS_CACHE_MAX = 2000
_PICKS_SEM = asyncio.Semaphore(6)


async def _get_cached_picks(entry_id: int, gw: int, is_finalized: bool) -> dict | None:
    key = (entry_id, gw)
    if is_finalized and key in _PICKS_CACHE:
        _PICKS_CACHE.move_to_end(key)
        return _PICKS_CACHE[key]

    try:
        async with _PICKS_SEM:
            data = await fpl.get_entry_picks(entry_id, gw)
    except Exception:
        return None

    if is_finalized and isinstance(data, dict):
        _PICKS_CACHE[key] = data
        _PICKS_CACHE.move_to_end(key)
        while len(_PICKS_CACHE) > _PICKS_CACHE_MAX:
            _PICKS_CACHE.popitem(last=False)
    return data


async def build_captain_history(
    entry_id: int,
    picks_gw: int,
    current_gw: int,
    window: int = 3,
) -> tuple[dict[int, int], int | None]:
    gws = [gw for gw in range(max(1, picks_gw - window), picks_gw) if gw >= 1]
    if not gws:
        return {}, None

    results = await asyncio.gather(
        *(_get_cached_picks(entry_id, gw, is_finalized=(gw < current_gw)) for gw in gws)
    )

    history: dict[int, int] = {}
    last_captain_id: int | None = None
    samples = 0

    for gw, data in zip(gws, results):
        picks = (data or {}).get("picks") or []
        if not picks:
            continue
        samples += 1
        cap_pick = next((p for p in picks if p.get("is_captain")), None)
        if cap_pick and cap_pick.get("element") is not None:
            cid = int(cap_pick["element"])
            history[cid] = history.get(cid, 0) + 1
            if gw == picks_gw - 1:
                last_captain_id = cid

    if samples:
        history["_samples"] = samples
    return history, last_captain_id

app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
async def read_index():
    return FileResponse("static/index.html")

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/api/entries/{entry_id}/leagues")
async def get_entry_leagues(entry_id: int):
    try:
        summary = await fpl.get_entry_summary(entry_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"FPL API error: {e}")

    classic_leagues = summary.get("leagues", {}).get("classic", [])
    return {
        "entry_id": entry_id,
        "team_name": summary.get("name"),
        "manager_name": f"{summary.get('player_first_name', '')} {summary.get('player_last_name', '')}".strip(),
        "current_gw": summary.get("current_event"),
        "leagues": [
            {
                "id": l["id"],
                "name": l["name"],
                "rank": l.get("entry_rank"),
                "league_type": l.get("league_type"),
            }
            for l in classic_leagues
        ],
    }

@app.get("/api/leagues/{league_id}")
async def get_league_dashboard(
    league_id: int,
    target_gw: int = Query(default=17, ge=2, le=38),
):
    try:
        bootstrap, standings = await asyncio.gather(
            fpl.get_bootstrap(),
            fpl.get_league_standings(league_id),
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"FPL API error: {e}")

    elements = bootstrap.get("elements", [])
    current_gw = next(
        (e["id"] for e in bootstrap.get("events", []) if e.get("is_current")),
        None,
    )
    elements_by_id = {p["id"]: p for p in elements}
    player_map = {p["id"]: p["web_name"] for p in elements}
    results = standings.get("standings", {}).get("results", [])

    picks_gw = max(1, target_gw - 1)

    async def enrich_team(r: dict):
        entry_id = r["entry"]
        history, transfers, picks_data = await asyncio.gather(
            fpl.get_entry_history(entry_id),
            fpl.get_entry_transfers(entry_id),
            fpl.get_entry_picks(entry_id, picks_gw),
        )
        chips = history.get("chips", [])
        fts = calc_free_transfers(chips, transfers, target_gw=target_gw)
        picks = picks_data.get("picks", [])
        bank = (picks_data.get("entry_history") or {}).get("bank", 0)
        events = bootstrap.get("events", [])
        profile = profile_manager(transfers, history, events, elements_by_id)
        recent_transfers = (transfers or [])[:25]
        recent_gw_cutoff = max(1, picks_gw - 4)
        recently_sold_ids = {
            int(tx["element_out"])
            for tx in recent_transfers
            if tx.get("element_out") is not None
            and int(tx.get("event") or 0) >= recent_gw_cutoff
        }
        predicted = predict_moves(
            picks,
            elements_by_id,
            bank=bank,
            max_moves=max(fts, 3),
            profile=profile,
        )
        current_gw = next(
            (e.get("id") for e in events if e.get("is_current")),
            picks_gw,
        )
        captain_history, last_captain_id = await build_captain_history(
            entry_id=entry_id,
            picks_gw=picks_gw,
            current_gw=int(current_gw or picks_gw),
            window=2,
        )

        swaps = {
            m["element_out"]: m["element_in"]
            for m in predicted
            if "element_out" in m and "element_in" in m
        }
        projected_squad = []
        for p in picks:
            orig_id = p.get("element")
            new_id = swaps.get(orig_id, orig_id)
            el = elements_by_id.get(new_id)
            if not el:
                continue

                projected_squad.append({
                **p,
                "element": new_id,
                "id": new_id,
                "web_name": el.get("web_name", ""),
                "element_type": el.get("element_type", 3),
                "ep_next": el.get("ep_next"),
                "form": el.get("form"),
                "points_per_game": el.get("points_per_game"),
                "status": el.get("status", "a"),
                "chance_of_playing_next_round": el.get(
                    "chance_of_playing_next_round"
                ),
                "pred_score": float(
                    el.get("ep_next")
                    or el.get("form")
                    or el.get("points_per_game")
                    or 0.0
                ),
                "is_new": new_id != orig_id,
            })
        predicted_lineup = predict_lineup(
            projected_squad,
            captain_history=captain_history,
            last_captain_id=last_captain_id,
            profile=profile,
        )
        actual_picks = sorted(picks or [], key=lambda x: x.get("position", 99))

        def _to_actual_node(pick):
            pid = pick.get("element")
            el = elements_by_id.get(pid, {})
            return {
                "id": pid,
                "web_name": el.get("web_name", ""),
                "element_type": el.get("element_type", 3),
                "is_new": False,
            }

        actual_lineup = {
            "starting_xi": [
                _to_actual_node(p) for p in actual_picks
                if p.get("position", 99) <= 11 and p.get("element") in elements_by_id
            ],
            "bench": [
                _to_actual_node(p) for p in actual_picks
                if p.get("position", 99) > 11 and p.get("element") in elements_by_id
            ],
            "captain_id": next((p.get("element") for p in actual_picks if p.get("is_captain")), None),
            "vice_captain_id": next((p.get("element") for p in actual_picks if p.get("is_vice_captain")), None),
        }

        return {
            "id": str(entry_id),
            "name": r["entry_name"],
            "manager": r["player_name"],
            "totalPoints": r["total"],
            "gwPoints": r["event_total"],
            "fts": fts,
            "chips": [f"{c['name']} (GW{c['event']})" for c in chips],
            "predictedMoves": predicted,
            "profile": profile,
            "predicted_lineup": predicted_lineup,
            "actual_lineup": actual_lineup,
            "squad": [elements_by_id[p["element"]]["web_name"] for p in picks if p["element"] in elements_by_id],
            "transfers": [
                {
                    "event": t["event"],
                    "in": player_map.get(t["element_in"], f"#{t['element_in']}"),
                    "out": player_map.get(t["element_out"], f"#{t['element_out']}"),
                }
                for t in transfers
            ],
        }

    teams = await asyncio.gather(*(enrich_team(r) for r in results[:20]))
    return {
        "league_id": league_id,
        "league_name": standings.get("league", {}).get("name"),
        "target_gw": target_gw,
        "current_gw": current_gw,
        "positions": {
            p["web_name"]: p["element_type"]
            for p in elements
        },
        "teams": teams,
    }
