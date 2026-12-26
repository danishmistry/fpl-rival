from collections import OrderedDict
import asyncio
import math
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from adapters.fpl import FPLAdapter
from engine.free_transfers import calc_free_transfers
from engine.predictor import predict_moves
from engine.profiler import profile_manager
from engine.lineup import predict_lineup
from engine.scout import generate_scout

app = FastAPI(title="FPL Rival Engine MVP")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://fpl-rival.onrender.com"],
    allow_methods=["GET"],
    allow_headers=["*"],
)
def public_scout_response(value):
    """Remove explanatory implementation details without mutating model output."""
    if isinstance(value, list):
        return [public_scout_response(item) for item in value]
    if not isinstance(value, dict):
        return value
    output = {}
    for key, item in value.items():
        if key in ('method', 'scope'):
            continue
        if key == 'captaincy_basis':
            if 'fallback' in str(item):
                item = 'Predicted points are unavailable; these captain choices are provisional.'
            elif 'Later-gameweek' in str(item):
                item = 'Captain choices for later weeks are provisional. Check again before the deadline.'
            else:
                item = 'Captain choices are for the upcoming gameweek. Check availability before the deadline.'
        output[key] = public_scout_response(item)
    return output


def public_server_error(status):
    if status in (502, 504):
        return 'We could not get the latest football data just now. Please wait a moment and try again.'
    if status == 503:
        return 'This feature is temporarily unavailable. Please try again shortly.'
    return 'Something went wrong on our side. Please try again in a moment. If it keeps happening, use Contact me at the bottom of the page.'


@app.exception_handler(HTTPException)
async def friendly_http_error(request, exc):
    from fastapi.responses import JSONResponse
    detail = public_server_error(exc.status_code) if exc.status_code >= 500 else exc.detail
    return JSONResponse(status_code=exc.status_code, content={'detail': detail}, headers=exc.headers)


@app.exception_handler(Exception)
async def friendly_unexpected_error(request, exc):
    import logging
    from fastapi.responses import JSONResponse
    logging.getLogger(__name__).error('Unhandled request failure', exc_info=(type(exc), exc, exc.__traceback__))
    return JSONResponse(status_code=500, content={'detail': public_server_error(500)})


fpl = FPLAdapter()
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
    entry_id: int, picks_gw: int, current_gw: int, window: int = 3, *, include_vice: bool = False,
) -> tuple[dict, int | None]:
    # Preserve the existing history window: the weeks before picks_gw.
    gws = list(range(max(1, picks_gw - window), picks_gw))
    if not gws:
        return {}, None
    results = await asyncio.gather(*(
        _get_cached_picks(entry_id, gw, is_finalized=(gw < current_gw))
        for gw in gws
    ))
    history = {}
    vice_counts = {}
    last_captain_id = None
    samples = 0
    for gw, data in zip(gws, results):
        picks = (data or {}).get("picks") or []
        if not picks:
            continue
        samples += 1
        if include_vice:
            vice = next((p.get('element') for p in picks if p.get('is_vice_captain')), None)
            if vice is not None:
                vice = int(vice)
                vice_counts[vice] = vice_counts.get(vice, 0) + 1
        cap_pick = next((p for p in picks if p.get("is_captain")), None)
        if cap_pick and cap_pick.get("element") is not None:
            cid = int(cap_pick["element"])
            history[cid] = history.get(cid, 0) + 1
            if gw == picks_gw - 1:
                last_captain_id = cid
    if samples:
        history["_samples"] = samples
    if include_vice:
        history['_vice_counts'] = vice_counts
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
    return {
        "entry_id": entry_id,
        "team_name": summary.get("name"),
        "manager_name": f"{summary.get('player_first_name', '')} {summary.get('player_last_name', '')}".strip(),
        "current_gw": summary.get("current_event"),
        "leagues": [
            {"id": league["id"], "name": league["name"],
             "rank": league.get("entry_rank"), "league_type": league.get("league_type")}
            for league in summary.get("leagues", {}).get("classic", [])
        ],
    }


def _next_points_projection(bootstrap):
    """Keep official next-GW estimates separate from recommendation scores."""
    gw = next((e["id"] for e in bootstrap.get("events", []) if e.get("is_next")), None)
    if gw is None:
        return None
    players = {}
    for player in bootstrap.get("elements", []):
        raw = player.get("ep_next")
        try:
            value = float(raw) if raw is not None and str(raw).strip() else None
        except (TypeError, ValueError):
            value = None
        if value is not None and not math.isfinite(value):
            value = None
        players[str(player["id"])] = value
    return {"gw": gw, "source": "FPL ep_next", "players": players}


@app.get("/api/leagues/{league_id}")
async def get_league_dashboard(
    league_id: int, target_gw: int = Query(default=17, ge=2, le=38),
    viewer_entry_id: Annotated[int | None, Query(ge=1)] = None,
):
    try:
        bootstrap, standings = await asyncio.gather(
            fpl.get_bootstrap(), fpl.get_league_standings(league_id),
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"FPL API error: {e}")

    events = bootstrap.get("events", [])
    current_gw = next((e["id"] for e in events if e.get("is_current")), None)
    if current_gw is None:
        current_gw = max((e["id"] for e in events if e.get("finished")), default=0)
    if not current_gw:
        raise HTTPException(status_code=409, detail="No published gameweek picks are available yet.")
    if target_gw > min(38, current_gw + 1):
        raise HTTPException(status_code=400, detail="Select an actual gameweek or the next gameweek.")

    is_prediction = target_gw > current_gw
    picks_gw = current_gw if is_prediction else target_gw
    elements_by_id = {p["id"]: p for p in bootstrap.get("elements", [])}
    player_map = {pid: p["web_name"] for pid, p in elements_by_id.items()}
    results = standings.get("standings", {}).get("results", [])

    async def enrich_team(r: dict):
        entry_id = r["entry"]
        history, transfers, picks_data = await asyncio.gather(
            fpl.get_entry_history(entry_id),
            fpl.get_entry_transfers(entry_id),
            fpl.get_entry_picks(entry_id, picks_gw),
        )
        picks = picks_data.get("picks") or []
        if not picks:
            raise HTTPException(status_code=502, detail=f"No GW{picks_gw} picks returned for team {entry_id}.")
        # Keep historical displays free of transfers/chips from later weeks.
        known_transfers = sorted(
            [t for t in (transfers or []) if int(t.get("event") or 0) <= picks_gw],
            key=lambda t: (int(t.get("event") or 0), t.get("time") or ""),
            reverse=True,
        )
        chips = [c for c in history.get("chips", []) if int(c.get("event") or 0) <= picks_gw]
        known_history = {
            **history, "chips": chips,
            "current": [h for h in history.get("current", []) if int(h.get("event") or 0) <= picks_gw],
        }
        fts = calc_free_transfers(chips, known_transfers, target_gw=target_gw)
        bank = (picks_data.get("entry_history") or {}).get("bank", 0)
        profile = profile_manager(known_transfers, known_history, events, elements_by_id)

        actual_picks = sorted(picks, key=lambda p: p.get("position", 99))

        def actual_node(pick):
            pid = pick["element"]
            el = elements_by_id[pid]
            return {"id": pid, "web_name": el.get("web_name", ""),
                    "element_type": el.get("element_type", 3), "is_new": False}

        actual_lineup = {
            "starting_xi": [actual_node(p) for p in actual_picks
                            if p.get("position", 99) <= 11 and p.get("element") in elements_by_id],
            "bench": [actual_node(p) for p in actual_picks
                      if p.get("position", 99) > 11 and p.get("element") in elements_by_id],
            "captain_id": next((p.get("element") for p in actual_picks if p.get("is_captain")), None),
            "vice_captain_id": next((p.get("element") for p in actual_picks if p.get("is_vice_captain")), None),
        }
        actual_lineup["formation"] = "-".join(
            str(sum(p["element_type"] == pos for p in actual_lineup["starting_xi"]))
            for pos in (2, 3, 4)
        )

        predicted = []
        predicted_lineup = None
        if is_prediction:
            # Free transfers set the base limit. The predictor permits one extra
            # move only when the historical profile allows a points hit.
            predicted = predict_moves(
                picks, elements_by_id, bank=bank, max_moves=fts, profile=profile,
            )
            captain_history, last_captain_id = await build_captain_history(
                entry_id=entry_id, picks_gw=picks_gw, current_gw=current_gw, window=2,
            )
            swaps = {m["element_out"]: m["element_in"] for m in predicted}
            projected_squad = []
            for p in picks:
                orig_id = p["element"]
                new_id = swaps.get(orig_id, orig_id)
                el = elements_by_id.get(new_id)
                if el is None:
                    raise HTTPException(status_code=502, detail=f"Missing player data for {new_id}.")
                # Pass the raw scoring inputs required by lineup._player_score.
                projected_squad.append({
                    **p, "element": new_id, "id": new_id,
                    "web_name": el.get("web_name", ""),
                    "element_type": el.get("element_type", 3),
                    "ep_next": el.get("ep_next"), "form": el.get("form"),
                    "points_per_game": el.get("points_per_game"),
                    "status": el.get("status", "a"),
                    "chance_of_playing_next_round": el.get("chance_of_playing_next_round"),
                    "is_new": new_id != orig_id,
                })
            predicted_lineup = predict_lineup(
                projected_squad, captain_history=captain_history,
                last_captain_id=last_captain_id, profile=profile,
            )

        entry_history = picks_data.get("entry_history") or {}
        return {
            "id": str(entry_id), "name": r["entry_name"], "manager": r["player_name"],
            "league_rank": r.get("rank"),
            "totalPoints": r["total"] if is_prediction else entry_history.get("total_points"),
            "gwPoints": r["event_total"] if is_prediction else entry_history.get("points"),
            "fts": fts, "chips": [f"{c['name']} (GW{c['event']})" for c in chips],
            "predictedMoves": predicted, "profile": profile,
            "predicted_lineup": predicted_lineup, "actual_lineup": actual_lineup,
            "actual_gw": picks_gw,
            "squad": [elements_by_id[p["element"]]["web_name"] for p in picks if p["element"] in elements_by_id],
            "transfers": [{"event": t["event"],
                           "in": player_map.get(t["element_in"], f"#{t['element_in']}"),
                           "out": player_map.get(t["element_out"], f"#{t['element_out']}")}
                          for t in known_transfers],
        }

    displayed_rows = results[:20]
    viewer_in_table = any(r["entry"] == viewer_entry_id for r in displayed_rows)

    async def load_extra_viewer():
        if viewer_entry_id is None or viewer_in_table:
            return None, None
        try:
            # Reuse a standings row if available, otherwise fetch the public
            # entry summary directly. No paging through the whole league.
            row = next((r for r in results if r["entry"] == viewer_entry_id), None)
            if row is None:
                summary = await fpl.get_entry_summary(viewer_entry_id)
                row = {
                    "entry": viewer_entry_id,
                    "entry_name": summary.get("name") or f"Team #{viewer_entry_id}",
                    "player_name": f"{summary.get('player_first_name', '')} {summary.get('player_last_name', '')}".strip(),
                    "total": summary.get("summary_overall_points"),
                    "event_total": summary.get("summary_event_points"),
                    "rank": next((l.get("entry_rank") for l in summary.get("leagues", {}).get("classic", [])
                                  if l.get("id") == league_id), None),
                }
            return await enrich_team(row), None
        except Exception:
            # A failed viewer lookup must not hide the league's top 20.
            return None, "Your team could not be loaded. Try Refresh League."

    try:
        loaded = await asyncio.gather(
            *(enrich_team(r) for r in displayed_rows), load_extra_viewer(),
        )
        teams = loaded[:-1]
        viewer_team, viewer_team_error = loaded[-1]
        if viewer_in_table:
            viewer_team = next(t for t in teams if t["id"] == str(viewer_entry_id))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"FPL API or prediction error: {e}")
    if not is_prediction:
        teams.sort(key=lambda t: t["totalPoints"] if t["totalPoints"] is not None else -1, reverse=True)
    return {
        "league_id": league_id, "league_name": standings.get("league", {}).get("name"),
        "target_gw": target_gw, "current_gw": current_gw,
        "picks_gw": picks_gw, "is_prediction": is_prediction,
        "prediction_move_policy": "free_transfers_plus_one_for_historical_hit_takers",
        "positions": {p["web_name"]: p["element_type"] for p in elements_by_id.values()},
        "teams": teams,
        "viewer_team": viewer_team,
        "viewer_team_error": viewer_team_error,
        "gameweek_deadline": next((e.get("deadline_time") for e in events if e["id"] == target_gw), None),
        "rank_basis": "Current mini-league rank (not historical rank)",
        "points_projection": _next_points_projection(bootstrap) if is_prediction else None,
    }


@app.get("/api/entries/{entry_id}/scout")
async def get_scout_plan(entry_id: int, risk: Annotated[int, Query(ge=0, le=2)] = 1, league_id: Annotated[int | None, Query(gt=0)] = None):
    """Public preview. Add server-side authentication/entitlements before charging."""
    if entry_id <= 0:
        raise HTTPException(status_code=400, detail="A valid team ID is required.")
    try:
        bootstrap, history, transfers = await asyncio.gather(
            fpl.get_bootstrap(), fpl.get_entry_history(entry_id), fpl.get_entry_transfers(entry_id),
        )
        events = bootstrap.get("events", [])
        current = next((e["id"] for e in events if e.get("is_current")), None)
        if current is None:
            current = max((e["id"] for e in events if e.get("finished")), default=0)
        start = next((e["id"] for e in events if e.get("is_next")), current + 1)
        if not current or start > 38:
            raise HTTPException(status_code=409, detail="No upcoming gameweek with a published squad is available.")
        picks = await fpl.get_entry_picks(entry_id, current)
        if picks.get("active_chip") == "freehit":
            raise HTTPException(status_code=409, detail="Your latest published squad is a temporary Free Hit team. Scout IQ needs your permanent squad; retry once it is published.")
        fts = calc_free_transfers(history.get("chips", []), transfers, target_gw=start)
        captain_history, _ = await build_captain_history(entry_id, current, current, window=5, include_vice=True)
        # Include the latest published choice without fetching that week again.
        latest = next((p.get("element") for p in picks.get("picks", []) if p.get("is_captain")), None)
        if latest is not None:
            latest = int(latest)
            captain_history[latest] = captain_history.get(latest, 0) + 1
            captain_history["_samples"] = captain_history.get("_samples", 0) + 1
        latest_vice = next((p.get('element') for p in picks.get('picks', []) if p.get('is_vice_captain')), None)
        captain_history['_last_vice_id'] = int(latest_vice) if latest_vice is not None else None
        if latest_vice is not None:
            vice_counts = captain_history.setdefault('_vice_counts', {})
            vice_counts[int(latest_vice)] = vice_counts.get(int(latest_vice), 0) + 1
        ownership = {}
        ownership_info = {'source': 'none', 'message': 'Balanced uses the standard Scout IQ recommendations.'}
        if risk != 1:
            from engine.scout_risk import global_ownership
            ownership = global_ownership(bootstrap.get('elements', []))
            ownership_info = {'source': 'global', 'message': 'Using global FPL ownership, independent of the selected mini-league.'}
        result = await generate_scout(bootstrap, picks, fts, start,
                                      captain_history=captain_history, last_captain_id=latest,
                                      risk=risk, ownership=ownership)
        response = {"entry_id": entry_id, "source_gw": current, **public_scout_response(result)}
        response['risk_preference'] = {'level': risk, **ownership_info}
        try:
            from engine.scout_compare import comparison_inputs
            response['comparison'] = comparison_inputs(bootstrap, picks, result, entry_id, current, fts)
        except Exception:
            response['comparison'] = {'available': False, 'reason': 'The points comparison is temporarily unavailable. Refresh League to retry.'}
        try:
            from engine.scout_feedback import attach_suggestions
            await asyncio.to_thread(attach_suggestions, response, bootstrap, entry_id)
        except Exception:
            response['feedback_notice'] = 'Feedback is temporarily unavailable. Your recommendations are unaffected.'
        return response
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=502, detail="Scout IQ could not fetch all required FPL data. Please retry.")


@app.get("/api/scout/review-data")
async def get_scout_review_data():
    """Read-only editor metadata. Export + deployment publishes changes."""
    import json
    from engine.scout_inputs import SOURCES, DEFAULT_PATH, load_inputs
    try:
        bootstrap = await fpl.get_bootstrap()
        elements = {p['id']: p for p in bootstrap.get('elements', [])}
        teams = {t['id']: t.get('short_name','') for t in bootstrap.get('teams', [])}
        from engine.scout_store import document as read_document, configured
        import os
        document = await asyncio.to_thread(read_document)
        return {'sources': SOURCES, 'document': document,
                'teams': [{'id': t['id'], 'name': t.get('name', t.get('short_name', '')), 'code': t.get('code')} for t in bootstrap.get('teams', [])],
                'publishing_configured': configured() and len(os.environ.get('SCOUT_ADMIN_TOKEN',''))>=32,
                'warnings': load_inputs(elements)['warnings'],
                'next_gw': next((e['id'] for e in bootstrap.get('events',[]) if e.get('is_next')), None),
                'players': [{'id':p['id'], 'code':str(p.get('code') or f"{p.get('first_name','')}|{p.get('second_name','')}|{p.get('web_name','')}"),
                             'name':p.get('web_name',''), 'team':teams.get(p.get('team'),'')} for p in elements.values()]}
    except Exception:
        raise HTTPException(status_code=502, detail="Review workspace could not load the current player roster.")


@app.get("/api/scout/import-drafts")
async def get_scout_import_drafts():
    """Read-only fetch of allowlisted sources; never approves or publishes inputs."""
    from engine.scout_import import cached_import
    try:
        bootstrap = await fpl.get_bootstrap()
        return await cached_import(bootstrap)
    except Exception:
        raise HTTPException(status_code=502, detail="Official-source import unavailable. Your saved drafts and approvals are unchanged.")


@app.get("/api/scout/news")
async def get_scout_news():
    from engine.scout_store import published_inputs
    from datetime import datetime, timezone
    try:
        bootstrap = await fpl.get_bootstrap()
        data = await asyncio.to_thread(published_inputs, {p['id']:p for p in bootstrap.get('elements',[])})
        if data['warnings'] and not data['items']:
            raise HTTPException(status_code=503, detail="Reviewed news is temporarily unavailable.")
        return {"items": sorted(data['items'],key=lambda i:i['reviewed_at'],reverse=True),
                "updated_at":datetime.now(timezone.utc).isoformat(), "warnings":data['warnings']}
    except HTTPException:raise
    except Exception:raise HTTPException(status_code=503, detail="Reviewed news is temporarily unavailable.")


def _require_scout_publisher(request):
    import os, secrets
    expected=os.environ.get('SCOUT_ADMIN_TOKEN','')
    if len(expected)<32:
        raise HTTPException(status_code=503, detail="Publishing is not configured. Set a strong SCOUT_ADMIN_TOKEN and durable database storage.")
    provided=request.headers.get('authorization','')
    if not secrets.compare_digest(provided.encode('utf-8'), ('Bearer '+expected).encode('utf-8')):
        raise HTTPException(status_code=401, detail="Publisher key is missing or incorrect.")


@app.post("/api/scout/publish")
async def publish_scout_input(request: Request):
    _require_scout_publisher(request)
    from engine.scout_store import save, document, Conflict, StoreUnavailable, configured
    from engine.scout_inputs import validate_item, timestamp
    from datetime import datetime, timezone
    if not configured():raise HTTPException(status_code=503, detail="Configure durable database storage before publishing.")
    try:
        body=bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>20000:raise HTTPException(status_code=413,detail="Input is too large.")
        import json
        data=json.loads(body)
        raw=data['item'];expected=data['expected_revision']
        if not isinstance(raw,dict) or raw.get('status') not in ('approved','withdrawn'):
            raise ValueError('Only reviewed approval or withdrawal can be published.')
        now=datetime.now(timezone.utc)
        if raw['status']=='approved':
            bootstrap=await fpl.get_bootstrap()
            raw={**raw,'reviewed_at':now.isoformat()}
            item=validate_item(raw,{p['id']:p for p in bootstrap.get('elements',[])},now)
            if timestamp(item['expires_at'])<=now:raise ValueError('Expired inputs cannot be approved.')
        else:
            doc=await asyncio.to_thread(document)
            old=next((i for i in doc['items'] if i['id']==raw.get('id')),None)
            if old is None:raise ValueError('This input has not been published.')
            item={**old,'status':'withdrawn','reviewed_at':now.isoformat()};item.pop('revision',None)
        result=await asyncio.to_thread(save,item,expected)
        return {"item":result,"message":"Published" if item['status']=='approved' else "Withdrawn"}
    except HTTPException:raise
    except Conflict as e:raise HTTPException(status_code=409,detail=str(e))
    except StoreUnavailable as e:raise HTTPException(status_code=503,detail=str(e))
    except (ValueError,KeyError,TypeError):raise HTTPException(status_code=400,detail="Check the source, player, dates, approval checkbox and revision before publishing.")
    except Exception:raise HTTPException(status_code=503,detail="Publishing could not be confirmed. Reload published inputs before retrying.")


async def _shared_league_page(league_id: int, page: int):
    """One public standings page per request; never crawl the whole league."""
    import json
    from urllib.request import Request as URLRequest, urlopen
    def fetch():
        url = f"https://fantasy.premierleague.com/api/leagues-classic/{league_id}/standings/?page_standings={page}"
        with urlopen(URLRequest(url, headers={"User-Agent": "FPL-Rival-Engine/1.0"}), timeout=15) as response:
            return json.load(response)
    return await asyncio.to_thread(fetch)


@app.get("/api/leagues/{league_id}/members")
async def get_shared_league_members(league_id: int, page: int = Query(default=1, ge=1, le=1000000)):
    if league_id < 1:
        raise HTTPException(status_code=400, detail="Invalid league link.")
    try:
        data = await _shared_league_page(league_id, page)
        table = data.get("standings", {})
        return {"league_id": league_id, "league_name": data.get("league", {}).get("name", "Mini-league"),
                "page": page, "has_next": bool(table.get("has_next")),
                "members": [{"id": r["entry"], "team_name": r.get("entry_name", ""),
                             "manager_name": r.get("player_name", ""), "rank": r.get("rank")}
                            for r in table.get("results", [])]}
    except Exception:
        raise HTTPException(status_code=502, detail="Could not load this league. Check the link or try again.")


def valid_bbc_sport_url(url):
    from urllib.parse import urlsplit, unquote
    if not isinstance(url, str) or len(url) > 2000 or any(ord(c) < 33 for c in url) or '\\' in url:
        return False
    try:
        parsed = urlsplit(url)
        path = unquote(parsed.path)
        return (parsed.scheme == 'https' and parsed.hostname in ('bbc.co.uk','www.bbc.co.uk','bbc.com','www.bbc.com')
                and not parsed.username and not parsed.password and parsed.port in (None,443)
                and (path == '/sport' or path.startswith('/sport/'))
                and '..' not in path.split('/') and '\\' not in path and not any(ord(c)<32 for c in path))
    except ValueError:
        return False


@app.get("/api/scout/news-link")
async def get_news_link():
    from engine.scout_store import news_link
    try:
        return await asyncio.to_thread(news_link)
    except Exception:
        raise HTTPException(status_code=503, detail="Team-news link is temporarily unavailable.")


@app.post("/api/scout/news-link")
async def update_news_link(request: Request):
    _require_scout_publisher(request)
    from engine.scout_store import save_news_link, Conflict, StoreUnavailable
    from urllib.parse import urlsplit, urlunsplit
    import json
    try:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4096:
                raise HTTPException(status_code=413, detail="Link is too long.")
        data = json.loads(body)
        url = data['url']
        if not isinstance(url, str) or len(url) > 2000:
            raise ValueError('Enter a BBC Sport link.')
        url = url.strip()
        if url:
            if not valid_bbc_sport_url(url):
                raise ValueError('Use an HTTPS BBC Sport link.')
        title = data.get('title', 'BBC Sport · Team news and press conferences')
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 180 or any(ord(c) < 32 for c in title):
            raise HTTPException(status_code=400, detail="Enter a title between 1 and 180 characters.")
        return await asyncio.to_thread(save_news_link, url, data['expected_revision'], title.strip())
    except HTTPException:
        raise
    except Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=400, detail="Enter a valid BBC Sport URL, or use Remove link.")
    except Exception:
        raise HTTPException(status_code=503, detail="Save could not be confirmed. Reload the link before retrying.")


@app.get('/api/scout/news-links')
async def get_news_links():
    from engine.scout_store import news_links
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse({'items': await asyncio.to_thread(news_links)}, headers={'Cache-Control': 'no-store'})
    except Exception:
        raise HTTPException(status_code=503, detail='News links are temporarily unavailable.')


@app.get('/api/scout/news-links/manage')
async def manage_news_links(request: Request):
    _require_scout_publisher(request)
    from engine.scout_store import news_links
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse({'items': await asyncio.to_thread(news_links, True)}, headers={'Cache-Control': 'no-store'})
    except Exception:
        raise HTTPException(status_code=503, detail='News links could not be loaded.')


@app.post('/api/scout/news-links')
async def publish_news_link(request: Request):
    _require_scout_publisher(request)
    from engine.scout_store import save_news_item, news_links, Conflict
    from datetime import datetime, timezone
    from urllib.parse import urlsplit
    import json, uuid
    try:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 6000:
                raise HTTPException(status_code=413, detail='News item is too large.')
        data = json.loads(body)
        expected = data['expected_revision']
        if type(expected) is not int or expected < 0:
            raise ValueError('Invalid revision. Reload news items.')
        pid = data.get('id')
        old = None
        if expected:
            old = next((i for i in await asyncio.to_thread(news_links, True) if i['id'] == pid), None)
            if old is None:
                raise ValueError('News item not found. Reload the list.')
        elif pid is not None:
            raise ValueError('New items must not have an ID.')
        if data.get('remove') is True:
            if not old:
                raise ValueError('Select a saved item to remove.')
            item = {**old, 'active': False}
            item.pop('revision', None)
        else:
            title, url = data.get('title'), data.get('url')
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 180 or any(ord(c)<32 for c in title):
                raise ValueError('Enter a title between 1 and 180 characters.')
            if not isinstance(url, str) or len(url) > 2000:
                raise ValueError('Enter a BBC Sport link.')
            url = url.strip()
            if not valid_bbc_sport_url(url):
                raise ValueError('Use an HTTPS BBC Sport URL.')
            selected_team = old.get('team') if old else None
            if 'team_id' in data:
                team_id = data['team_id']
                selected_team = None
                if team_id is not None:
                    if type(team_id) is not int or team_id <= 0:
                        raise ValueError('Choose a team from the dropdown, or No specific team.')
                    bootstrap = await fpl.get_bootstrap()
                    team = next((t for t in bootstrap.get('teams', []) if t['id'] == team_id), None)
                    if not team:
                        raise ValueError('This team is unavailable. Reload the review page.')
                    selected_team = {'id': team['id'], 'name': team['name'], 'code': team.get('code')}
            expiry = datetime.fromisoformat(str(data.get('expires_at', '')).replace('Z','+00:00'))
            if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
                raise ValueError('Choose an expiry date and time in the future.')
            item = {'id': pid or str(uuid.uuid4()), 'title': title.strip(), 'url': url,
                    'expires_at': expiry.astimezone(timezone.utc).isoformat(), 'active': True, 'team': selected_team}
        return await asyncio.to_thread(save_news_item, item, expected)
    except HTTPException:
        raise
    except Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(status_code=400, detail='Check the title, BBC URL, expiry and saved revision. '+str(e))
    except Exception:
        raise HTTPException(status_code=503, detail='Save could not be confirmed. Reload the list before retrying.')


@app.get('/api/scout/feedback/players/{player_id}')
async def player_feedback_matches(player_id: int):
    if player_id <= 0:
        raise HTTPException(400, 'A valid player is required.')
    from engine.scout import public_data
    from engine.scout_feedback import register_many
    from datetime import datetime, timezone, timedelta
    bootstrap = await fpl.get_bootstrap()
    player = next((p for p in bootstrap['elements'] if p['id'] == player_id), None)
    if not player:
        raise HTTPException(404, 'Player not found.')
    history, fixtures = await asyncio.gather(public_data(f'element-summary/{player_id}/'), public_data('fixtures/'))
    played = {h['fixture']: h for h in history.get('history', []) if h.get('minutes', 0) > 0}
    teams = {t['id']: t['name'] for t in bootstrap['teams']}
    now = datetime.now(timezone.utc)
    items = []
    opponents = []
    for fixture in sorted(fixtures, key=lambda f: f.get('kickoff_time') or '', reverse=True):
        if fixture['id'] not in played or not fixture.get('finished') or not fixture.get('kickoff_time'):
            continue
        kickoff = datetime.fromisoformat(fixture['kickoff_time'].replace('Z', '+00:00'))
        expiry = kickoff + timedelta(days=14)
        if expiry <= now or kickoff > now:
            continue
        context = {'version': 1, 'player_id': player_id, 'fixture_id': fixture['id'], 'kickoff': fixture['kickoff_time'],
                   'gw': fixture.get('event'), 'title': player['web_name'] + ' · ' + teams[fixture['team_h']] + ' vs ' + teams[fixture['team_a']]}
        opponent_id = played[fixture['id']].get('opponent_team')
        if opponent_id not in teams:
            opponent_id = fixture['team_a'] if player.get('team') == fixture['team_h'] else fixture['team_h'] if player.get('team') == fixture['team_a'] else None
        opponents.append(teams.get(opponent_id, teams[fixture['team_h']] + ' / ' + teams[fixture['team_a']]))
        items.append(('eye', context, expiry.isoformat()))
        if len(items) == 6:
            break
    ids = await asyncio.to_thread(register_many, items) if items else []
    return {'items': [{'id': key, **item[1], 'opponent': opponent} for key, item, opponent in zip(ids, items, opponents)]}


@app.get('/api/scout/feedback/{target_id}')
async def read_scout_feedback(target_id: str, request: Request):
    from engine.scout_feedback import summary, voter_id
    from fastapi.responses import JSONResponse
    try:
        voter = voter_id(request.headers.get('x-feedback-browser')) if request.headers.get('x-feedback-browser') else None
        data = await asyncio.to_thread(summary, target_id, voter)
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post('/api/scout/feedback/{target_id}')
async def save_scout_feedback(target_id: str, request: Request):
    import json
    from engine.scout_feedback import vote
    from fastapi.responses import JSONResponse
    body = b''
    async for chunk in request.stream():
        body += chunk
        if len(body) > 2048:
            raise HTTPException(413, 'Feedback is too large.')
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError('Please choose your feedback before saving.')
        result = await asyncio.to_thread(vote, target_id, request.headers.get('x-feedback-browser'), payload.get('ratings'))
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))


@app.get('/api/scout/feedback-review')
async def review_scout_feedback(request: Request, kind: str = '', page: int = Query(1, ge=1)):
    _require_scout_publisher(request)
    from engine.scout_feedback import review_feedback
    from fastapi.responses import JSONResponse
    try:
        result = await asyncio.to_thread(review_feedback, kind, page)
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post('/api/scout/archive/capture')
async def capture_scout_archive(request: Request, entry_id: int = Query(..., gt=0), force: bool = False):
    _require_scout_publisher(request)
    from engine.scout_archive import capture
    try:
        return await capture(entry_id, calc_free_transfers, force)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=503, detail='Archive capture failed. No successful capture was confirmed; please retry.')


@app.get('/api/scout/archive')
async def list_scout_archive(request: Request, entry_id: int = Query(..., gt=0), page: int = Query(1, ge=1)):
    _require_scout_publisher(request)
    from engine.scout_archive import listing
    from fastapi.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(listing, entry_id, page), headers={'Cache-Control': 'no-store'})


@app.get('/api/scout/archive/{archive_id}')
async def download_scout_archive(archive_id: str, request: Request):
    _require_scout_publisher(request)
    from engine.scout_archive import download
    from fastapi.responses import JSONResponse
    try:
        data = await asyncio.to_thread(download, archive_id)
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/form/players")
async def get_form_players():
    from engine.player_outlook import catalogue
    try:
        return {"players": catalogue(await fpl.get_bootstrap())}
    except Exception:
        raise HTTPException(status_code=502, detail="Player search could not load. Please try again.")


@app.get("/api/form/outlook")
async def get_player_outlook(ids: str):
    from engine.player_outlook import outlook
    from engine.scout import public_data
    try:
        parts = ids.split(',')
        if not 1 <= len(parts) <= 3 or any(not p.isdigit() for p in parts):
            raise ValueError()
        selected = list(dict.fromkeys(int(p) for p in parts))
    except ValueError:
        raise HTTPException(status_code=400, detail="Choose one to three players.")
    try:
        bootstrap, fixtures = await asyncio.gather(fpl.get_bootstrap(), public_data('fixtures/'))
        elements = {p['id']: p for p in bootstrap.get('elements', [])}
        if any(pid not in elements for pid in selected):
            raise HTTPException(status_code=400, detail="A selected player is no longer available.")
        summaries = await asyncio.gather(*(public_data(f'element-summary/{pid}/') for pid in selected), return_exceptions=True)
        return {"players": [outlook(bootstrap, fixtures, elements[pid], summary)
                if isinstance(summary, dict) else {"id": pid, "error": "History unavailable. Please retry."}
                for pid, summary in zip(selected, summaries)]}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="Player outlook could not load. Please try again.")
