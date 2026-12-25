"""Scout IQ preview: explainable five-GW advice, independent of rival prediction."""
from engine.scout_risk import order_candidates
from engine.scout_inputs import relevant, apply_to_player
from engine.scout_store import published_inputs as load_inputs
import asyncio
import json
import time
import math
from collections import Counter, OrderedDict
from urllib.request import Request, urlopen

FORMATIONS = [(3,4,3),(3,5,2),(4,3,3),(4,4,2),(4,5,1),(5,3,2),(5,4,1)]
_CACHE = OrderedDict()
_SEM = asyncio.Semaphore(4)


def number(value, default=0.0):
    try:
        return float(value) if value is not None else default
    except (ValueError, TypeError):
        return default


async def public_data(path):
    """Fixed FPL endpoints only, bounded concurrency, 15-minute bounded cache."""
    if not (path == 'fixtures/' or (path.startswith('element-summary/') and path.split('/')[1].isdigit())):
        raise ValueError('Unsupported FPL endpoint')
    async with _SEM:
        cached = _CACHE.get(path)
        if cached and time.monotonic() - cached[0] < 900:
            _CACHE.move_to_end(path)
            return cached[1]
        def fetch():
            request = Request('https://fantasy.premierleague.com/api/' + path,
                              headers={'User-Agent': 'FPL-Rival-Engine/1.0', 'Accept': 'application/json'})
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        data = await asyncio.to_thread(fetch)
        _CACHE[path] = (time.monotonic(), data)
        _CACHE.move_to_end(path)
        while len(_CACHE) > 200:
            _CACHE.popitem(last=False)
        return data


def shortlist(elements, owned_ids):
    # Research a bounded shortlist. Never claim this is an exhaustive market scan.
    ids = set(owned_ids)
    for position in (1,2,3,4):
        candidates = [p for p in elements if p.get('element_type') == position
                      and p.get('status', 'a') not in ('i','s','u')
                      and number(p.get('minutes')) >= 180]
        # Season returns first, recent delivered form second; no xG ranking.
        ranked = sorted(candidates, key=lambda p: (
            number(p.get('points_per_game')) + number(p.get('form')) * .35,
            number(p.get('total_points'))), reverse=True)
        # Include budget options so expensive stars don't occupy the whole pool.
        ids.update(p['id'] for p in ranked[:8])
        budget = sorted(candidates, key=lambda p: number(p.get('total_points')) / max(number(p.get('now_cost')),1), reverse=True)
        ids.update(p['id'] for p in budget[:4])
    return ids


def player_evidence(player, summary, fixtures, teams, weeks, completed):
    rows = [h for h in summary.get('history', []) if h.get('round') in completed]
    if not rows:
        return None
    observed = sorted({h['round'] for h in rows})[-6:]
    # Six latest completed GWs, including zero-minute rows (no cherry-picked appearances).
    rows = [h for h in rows if h['round'] in observed]
    totals = {gw: sum(number(h.get('total_points')) for h in rows if h['round'] == gw) for gw in observed}
    ppg = sum(totals.values()) / len(observed)
    consistency = sum(v >= 4 for v in totals.values()) / len(observed)
    minutes = sum(number(h.get('minutes')) for h in rows) / len(rows)
    start_share = sum(number(h.get('starts')) if h.get('starts') is not None else (number(h.get('minutes')) >= 60) for h in rows) / len(rows)
    penalty = player.get('penalties_order') == 1
    base = ppg * .7 + consistency * 1.5 + min(minutes / 90,1) + min(start_share,1) * .5 + (.15 if penalty else 0)
    chance = number(player.get('chance_of_playing_next_round'),100)
    status = player.get('status','a')
    unavailable = status in ('i','s','u') or chance == 0
    availability = 0 if unavailable else min(1,max(0,chance/100))
    fx_by_week = []
    for gw in weeks:
        entries = []
        for fx in fixtures:
            if fx.get('event') != gw or player.get('team') not in (fx.get('team_h'),fx.get('team_a')):
                continue
            home = fx.get('team_h') == player.get('team')
            opponent = fx.get('team_a') if home else fx.get('team_h')
            difficulty = number(fx.get('team_h_difficulty' if home else 'team_a_difficulty'),3)
            factor = max(.9,min(1.1,1 + (3-difficulty)*.05))
            entries.append({'opponent': teams.get(opponent,str(opponent)), 'home':home,
                            'difficulty':difficulty,'factor':factor})
        fx_by_week.append({'gw':gw,'fixtures':entries,
                          'score':round(base * sum(f['factor'] for f in entries) * availability,2)})
    xgi_rows = [h for h in rows if h.get('expected_goal_involvements') is not None]
    if len(xgi_rows) == len(rows):
        xgi = sum(number(h['expected_goal_involvements']) for h in rows)
        actual = sum(number(h.get('goals_scored')) + number(h.get('assists')) for h in rows)
        underlying = f'Chance quality suggests about {xgi:.1f} goals and assists combined; the player actually recorded {actual:g} across the matches checked. This is extra context and does not change our rating.'
    else:
        underlying = 'Chance-quality data is incomplete. It does not affect this recommendation.'
    role = f'{minutes:.0f} minutes per match on average. Regular-start estimate: {start_share:.0%}, using starts or appearances of at least 60 minutes when starts are unavailable.'
    if penalty:
        role += ' Listed as first-choice penalty taker, but this can change.'
    return {'id':player['id'],'name':player.get('web_name',''), 'position':player['element_type'],
            'team':player.get('team'),'price':number(player.get('now_cost'))/10,
            'score':round(sum(w['score'] for w in fx_by_week),2), 'weeks':fx_by_week,
            'ppg':round(ppg,2),'consistency':round(consistency,2),'minutes':round(minutes),
            'samples':len(observed),'role':role,'underlying':underlying,
            'available':not unavailable and chance >=75 and status != 'd',
            'status':status,'confidence':'Only a few recent gameweeks available' if len(observed)<3 else 'Based on recent matches',
            'penalties':penalty}


def choose_lineup(players, gw):
    def score(p):
        return next((w['score'] for w in p['weeks'] if w['gw']==gw),0)
    groups = {pos:sorted([p for p in players if p['position']==pos],key=score,reverse=True) for pos in (1,2,3,4)}
    if not groups[1]:
        return None
    best = None
    for formation in FORMATIONS:
        if any(len(groups[pos])<n for pos,n in zip((2,3,4),formation)):
            continue
        xi = groups[1][:1] + [p for pos,n in zip((2,3,4),formation) for p in groups[pos][:n]]
        total = sum(score(p) for p in xi)
        if best is None or total>best[0]:
            best=(total,formation,xi)
    if best is None:
        return None
    ids={p['id'] for p in best[2]}
    bench=groups[1][1:]+sorted([p for p in players if p['id'] not in ids and p['position']!=1],key=score,reverse=True)
    captains=sorted([p for p in best[2] if p['position']!=1 and p['available'] and not next((w.get('review_caution',False) for w in p['weeks'] if w['gw']==gw),False) and score(p)>0],key=score,reverse=True)
    node=lambda p:{'id':p['id'],'name':p['name'],'position':p['position'],'score':score(p),'available':p['available'] and not next((w.get('review_ruled_out',False) or w.get('review_caution',False) for w in p['weeks'] if w['gw']==gw),False)}
    return {'gw':gw,'formation':'-'.join(map(str,best[1])),'starting_xi':[node(p) for p in best[2]],
            'bench':[node(p) for p in bench], 'captain_id':captains[0]['id'] if captains else None,
            'vice_captain_id':captains[1]['id'] if len(captains)>1 else None,
            'score':round(best[0],2)}


def captain_preference(player_id, history=None, last_captain_id=None):
    """Actual vice-captain choices are weaker preferences, never projected points."""
    history = history or {}
    samples = max(1, number(history.get('_samples')))
    captain_share = min(1, max(0, number(history.get(player_id)) / samples))
    vice_counts = history.get('_vice_counts') or {}
    vice_share = min(1, max(0, number(vice_counts.get(player_id)) / samples))
    return min(.5, .4 * captain_share + (.1 if player_id == last_captain_id else 0)
               + .15 * vice_share + (.025 if player_id == history.get('_last_vice_id') else 0))


def apply_planned_captaincy(lineup, squad, elements, summaries, completed, history=None, last_captain_id=None, *, form_mode="current", include_ranking=False):
    """Week-specific captain preference, independent of transfer and XI ratings.

    A provisional ranking, not a calibrated points forecast. Use only completed
    observations and actual manager choices; never recycle ep_next for later weeks.
    """
    if form_mode not in ("current", "season"):
        raise ValueError("Unknown captaincy experiment")
    history = history or {}
    samples = max(1, number(history.get('_samples')))
    starters = {p['id'] for p in lineup['starting_xi']}
    ranked = []
    for player in squad:
        if player['id'] not in starters or player['position'] == 1 or not player['available']:
            continue
        week = next((w for w in player['weeks'] if w['gw'] == lineup['gw']), {})
        fixtures = week.get('fixtures', [])
        if not fixtures or week.get('review_caution') or week.get('review_ruled_out'):
            continue
        rows = [r for r in summaries.get(player['id'], {}).get('history', []) if r.get('round') in completed]
        if not rows:
            continue
        minutes = sum(max(0, min(90, number(r.get('minutes')))) for r in rows)
        if minutes <= 0:
            continue
        recent_rate = max(0, sum(number(r.get('total_points')) for r in rows)) * 90 / minutes
        element = elements.get(player['id'], {})
        season_minutes = max(0, number(element.get('minutes')))
        season_rate = max(0, number(element.get('total_points'))) * 90 / season_minutes if season_minutes else recent_rate
        # Reduce the influence of a very short run of high-scoring appearances.
        recent_weight = .5 * min(1, minutes / 540)
        rate = recent_weight * recent_rate + (1 - recent_weight) * season_rate
        if form_mode == "season":
            adjustment = max(-.10, min(.10, .20 * min(1, minutes / 540) * (recent_rate / season_rate - 1))) if season_rate > 0 else 0
            rate = season_rate * (1 + adjustment)
        expected_minutes = minutes / len(rows)
        starts = sum(min(1, max(0, number(r.get('starts')))) if r.get('starts') is not None
                     else float(number(r.get('minutes')) >= 60) for r in rows) / len(rows)
        fixture_weight = sum(max(.65, min(1.35, 1 + (3 - number(f.get('difficulty'), 3)) * .15
                                         + (.05 if f.get('home') else -.05))) for f in fixtures)
        availability = min(1, max(0, number(element.get('chance_of_playing_next_round'), 100) / 100))
        merit = rate * expected_minutes / 90 * (.75 + .25 * starts) * fixture_weight * availability
        if merit <= 0 or not math.isfinite(merit):
            continue
        bonus = captain_preference(player['id'], history, last_captain_id)
        ranked.append((merit + bonus, merit, -player['id'], player['id']))
    ranked.sort(reverse=True)
    if include_ranking:
        lineup['ranking'] = [{'id': r[3], 'score': r[0], 'merit': r[1], 'preference': r[0]-r[1]} for r in ranked]
    lineup['captain_id'] = ranked[0][3] if ranked else None
    lineup['vice_captain_id'] = ranked[1][3] if len(ranked) > 1 else None
    lineup['captaincy_basis'] = 'Later-gameweek captain choices account for fixtures, likely playing time and recent captain and vice-captain choices. These are provisional, not predicted points.'
    return lineup


def apply_upcoming_captaincy(lineup, squad, elements, history=None, last_captain_id=None):
    """Use official next-week estimates; loyalty is a bounded preference, not points."""
    history = history or {}
    samples = max(1, number(history.get('_samples')))
    starters = {p['id'] for p in lineup['starting_xi']}
    ranked = []
    for player in squad:
        if player['id'] not in starters or player['position'] == 1 or not player['available']:
            continue
        week = next((w for w in player['weeks'] if w['gw'] == lineup['gw']), {})
        if not week.get('fixtures') or week.get('review_caution') or week.get('review_ruled_out'):
            continue
        raw = elements.get(player['id'], {}).get('ep_next')
        try:
            estimate = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(estimate):
            continue
        bonus = captain_preference(player['id'], history, last_captain_id)
        ranked.append((estimate + bonus, estimate, -player['id'], player['id']))
    if ranked:
        ranked.sort(reverse=True)
        lineup['captain_id'] = ranked[0][3]
        lineup['vice_captain_id'] = ranked[1][3] if len(ranked) > 1 else None
        lineup['captaincy_basis'] = 'Next-gameweek predicted points, with up to 0.5 preference points for recent captain and vice-captain choices. This preference does not increase predicted points.'
    else:
        lineup['captaincy_basis'] = 'Predicted points unavailable for eligible starters; fixtures, likely playing time and recent captain and vice-captain choices provide a provisional fallback.'
    return lineup


def build_plan(bootstrap, fixtures, summaries, picks_data, fts, start_gw, reviewed_items=None, now=None, captain_history=None, last_captain_id=None, risk=1, ownership=None):
    if risk not in (0, 1, 2):
        raise ValueError("Invalid risk preference")
    ownership = ownership or {}
    reviewed_items=reviewed_items or []
    weeks=list(range(start_gw,min(38,start_gw+4)+1))
    if not weeks:
        raise ValueError('No remaining gameweeks this season.')
    elements={p['id']:p for p in bootstrap.get('elements',[])}
    owned=[p['element'] for p in picks_data.get('picks',[])]
    if len(owned)!=15 or len(set(owned))!=15:
        raise ValueError('A complete published 15-player squad is required.')
    completed={e['id'] for e in bootstrap.get('events',[]) if e.get('finished') and e['id']<start_gw}
    completed=set(sorted(completed)[-6:])
    teams={t['id']:t.get('short_name',t.get('name','')) for t in bootstrap.get('teams',[])}
    evidence={}
    for pid, summary in summaries.items():
        if pid in elements and isinstance(summary,dict):
            p=player_evidence(elements[pid],summary,fixtures,teams,weeks,completed)
            if p is not None: evidence[pid]=apply_to_player(p,reviewed_items,bootstrap.get('events',[]),now)
    missing=[pid for pid in owned if pid not in evidence]
    if missing:
        raise ValueError('Recent match history is missing for one or more squad players. Refresh later; no speculative plan was generated.')
    squad=[evidence[pid] for pid in owned]
    if Counter(p['position'] for p in squad)!=Counter({1:2,2:5,3:5,4:3}):
        raise ValueError('Published squad has unexpected positional counts.')
    bank=number((picks_data.get('entry_history') or {}).get('bank'))
    initial_bank=bank
    free_transfers=max(0,min(5,int(fts)))
    steps=[]
    purchased=set()
    sold=set()
    for index,gw in enumerate(weeks):
        remaining=weeks[index:]
        bank_before=bank
        ft_before=free_transfers
        moves=[]
        alternatives=[]
        # Re-score after every accepted move: budget, club limits, ownership and
        # the starting-XI baseline must all reflect earlier moves this week.
        while free_transfers>0:
            owned_now={p['id'] for p in squad}
            club_counts=Counter(p['team'] for p in squad)
            baseline=[choose_lineup(squad,w) for w in remaining]
            baseline_score=sum(l['score'] for l in baseline)
            candidates=[]
            for outgoing in squad:
                # Avoid churn: keep planned purchases throughout this short horizon.
                if outgoing['id'] in purchased:
                    continue
                for incoming in evidence.values():
                    if incoming['id'] in owned_now or incoming['id'] in sold or incoming['position']!=outgoing['position'] or not incoming['available'] or incoming['samples']<3 or incoming['minutes']<60:
                        continue
                    if next((w.get('review_block_buy',False) for w in incoming['weeks'] if w['gw']==gw),False):
                        continue
                    if club_counts[incoming['team']] - (incoming['team']==outgoing['team']) >=3:
                        continue
                    cost=number(elements[incoming['id']].get('now_cost'))-number(elements[outgoing['id']].get('now_cost'))
                    if cost>bank:
                        continue
                    trial=[incoming if p['id']==outgoing['id'] else p for p in squad]
                    projected=[choose_lineup(trial,w) for w in remaining]
                    gain=round(sum(l['score'] for l in projected)-baseline_score,2)
                    immediate_gain=round(projected[0]['score']-baseline[0]['score'],2)
                    # Wait if the move does not improve this week's XI. Re-evaluate
                    # next week rather than buying early for later fixtures alone.
                    if gain < max(1.0,baseline_score*.02) or immediate_gain<=0:
                        continue
                    candidates.append({'out':outgoing['name'],'out_id':outgoing['id'], 'in':incoming['name'],'in_id':incoming['id'],
                                       'reviewed_inputs':relevant(incoming.get('reviewed_inputs',[]),gw,bootstrap.get('events',[]),now),
                                       'rating_gain':gain,'week_gain':immediate_gain,'price':incoming['price'],
                                       'market_bank_after':round((bank-cost)/10,1),'cost_tenths':cost,
                                       'reason':f"{incoming['ppg']:.1f} points per gameweek recently; {incoming['minutes']} minutes per match on average; {incoming['consistency']:.0%} of gameweeks checked returned at least 4 points.",
                                       'affordability':'Check your exact selling price and available money in Fantasy Premier League before making this move.'})
            order_candidates(candidates, risk, ownership)
            if not candidates:
                break
            move=candidates[0]
            alternatives=candidates[1:3]
            moves.append(move)
            squad=[evidence[move['in_id']] if p['id']==move['out_id'] else p for p in squad]
            bank-=move['cost_tenths']
            purchased.add(move['in_id'])
            sold.add(move['out_id'])
            free_transfers-=1
        move=moves[0] if moves else None  # Compatibility for older API consumers.
        action=(f'Consider {len(moves)} transfers' if len(moves)>1 else 'Consider transfer') if moves else ('Hold — no free transfers' if ft_before==0 else ('Hold — at FT cap' if ft_before==5 else 'Roll transfer'))
        lineup=choose_lineup(squad,gw)
        apply_planned_captaincy(lineup, squad, elements, summaries, completed, captain_history, last_captain_id)
        if gw == start_gw and any(e.get('is_next') and e['id'] == gw for e in bootstrap.get('events', [])):
            apply_upcoming_captaincy(lineup, squad, elements, captain_history, last_captain_id)
        for node in lineup['starting_xi']+lineup['bench']:
            node['is_new']=node['id'] in {m['in_id'] for m in moves}
            node['is_planned']=node['id'] in purchased
        players=[{**p,'decision':('Planned purchase' if p['id'] in purchased else ('Monitor' if not p['available'] or any((w.get('review_caution') or w.get('review_ruled_out')) for w in p['weeks'] if w['gw']==gw) or p['minutes']<60 or p['samples']<3 else 'Hold'))} for p in squad]
        next_fts=min(5,free_transfers+1)
        steps.append({'gw':gw,'action':action,'move':move,'moves':moves,
                      'alternatives':alternatives,
                      'fts_before':ft_before,'transfers_used':len(moves),
                      'fts_after':free_transfers,'fts_next':next_fts if gw<38 else None,
                      'bank_before':round(bank_before/10,1),'bank_after':round(bank/10,1),
                      'roll_reason':None if move else ('Keep your team this week. You have no free transfers, and this plan avoids points deductions.' if ft_before==0 else 'Save your free transfer. We found no affordable move that improves your team enough both this week and across the rest of the plan.'),
                      'lineup':lineup,'players':players,'reviewed_inputs':relevant(reviewed_items,gw,bootstrap.get('events',[]),now)})
        free_transfers=next_fts
    first=steps[0]
    return {'start_gw':start_gw,'end_gw':weeks[-1],'fts':fts,'bank':initial_bank/10,
            'action':first['action'],'move':first['move'],'moves':first['moves'],'alternatives':first['alternatives'],
            'steps':steps,'lineups':[step['lineup'] for step in steps],
            'players':first['players'],'candidate_count':len(evidence)-len(owned),
            'lineup_basis':'Each pitch includes all transfers planned up to that gameweek. NEW marks all players brought in that week.',
            'notice':'A five-week plan that can change as new information arrives. We only use free transfers, so there are no points deductions. Unused transfers are saved for later, up to five. Each week builds on the previous week’s team and budget. Check your selling prices and any transfers you have already made in Fantasy Premier League. Ratings compare players; they are not predicted points.',
            'method':'We look at the last six completed gameweeks. Points scored and how often a player gets at least four points matter most. Playing time, regular starts and penalty duties also help. Fixtures make a smaller difference: each match can raise or lower the rating by up to 10%. Weeks with no match or two matches are included.\n\nWe suggest a transfer only when it improves your starting team this week and across the remaining weeks by at least 2%, with a minimum gain of one rating point. This rating is for comparing options; it is not a points forecast. After each move we check your updated squad, budget and club limits again. We can suggest several free transfers, but save them when no suitable improvement is found. You gain one free transfer each week, up to five. We check moves one at a time, so there may be better combinations we have not found.',
            'scope':'We check up to 12 players in each position, plus your squad and any extra players recommended in reviewed news. Players bought in this plan are kept; players sold are not bought back during the five weeks. We assume current prices, form, playing roles and fitness stay the same, and do not plan future chips. Use Refresh League each gameweek to update the advice.'}



async def generate_scout(bootstrap,picks_data,fts,start_gw,fetch=public_data, *, captain_history=None, last_captain_id=None, risk=1, ownership=None):
    owned={p['element'] for p in picks_data.get('picks',[])}
    ids=shortlist(bootstrap.get('elements',[]),owned)
    reviewed=await asyncio.to_thread(load_inputs,{p['id']:p for p in bootstrap.get('elements',[])})
    active={i['id']:i for gw in range(start_gw,min(38,start_gw+4)+1) for i in relevant(reviewed['items'],gw,bootstrap.get('events',[]))}
    ids.update(i['player_id'] for i in active.values() if i['action']=='recommend')
    fixtures=await fetch('fixtures/')
    results=await asyncio.gather(*(fetch(f'element-summary/{pid}/') for pid in sorted(ids)),return_exceptions=True)
    summaries={pid:data for pid,data in zip(sorted(ids),results) if isinstance(data,dict)}
    result=build_plan(bootstrap,fixtures,summaries,picks_data,fts,start_gw,list(active.values()), captain_history=captain_history, last_captain_id=last_captain_id, risk=risk, ownership=ownership)
    result['review_warnings']=reviewed['warnings']
    result['method'] += " Reviewed podcast tips add players for us to consider, without boosting their rating. Advice to avoid a player, conditional tips and fitness doubts stop us recommending a purchase for the relevant week. Players confirmed out get a zero rating for that week. We use newer team news when reports disagree, but good news does not remove an official injury warning. Old updates expire. News does not change the official points estimates in head-to-head comparisons."
    result['failed_histories']=sum(isinstance(r,Exception) for r in results)
    return result
