"""Scout IQ preview: explainable five-GW advice, independent of rival prediction."""
import asyncio
import json
import time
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
        underlying = f'{xgi:.1f} xGI versus {actual:g} goals + assists over the sample. Context only; not used to override the rating.'
    else:
        underlying = 'Underlying data incomplete; no underlying-stat adjustment.'
    role = f'{minutes:.0f} minutes per fixture; {start_share:.0%} start/60-minute proxy.'
    if penalty:
        role += ' Listed first in penalty order; not a guarantee.'
    return {'id':player['id'],'name':player.get('web_name',''), 'position':player['element_type'],
            'team':player.get('team'),'price':number(player.get('now_cost'))/10,
            'score':round(sum(w['score'] for w in fx_by_week),2), 'weeks':fx_by_week,
            'ppg':round(ppg,2),'consistency':round(consistency,2),'minutes':round(minutes),
            'samples':len(observed),'role':role,'underlying':underlying,
            'available':not unavailable and chance >=75 and status != 'd',
            'status':status,'confidence':'Limited sample' if len(observed)<3 else 'Recent evidence available',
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
    captains=sorted([p for p in best[2] if p['position']!=1 and p['available'] and score(p)>0],key=score,reverse=True)
    node=lambda p:{'id':p['id'],'name':p['name'],'position':p['position'],'score':score(p),'available':p['available']}
    return {'gw':gw,'formation':'-'.join(map(str,best[1])),'starting_xi':[node(p) for p in best[2]],
            'bench':[node(p) for p in bench], 'captain_id':captains[0]['id'] if captains else None,
            'vice_captain_id':captains[1]['id'] if len(captains)>1 else None,
            'score':round(best[0],2)}


def build_plan(bootstrap, fixtures, summaries, picks_data, fts, start_gw):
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
            if p is not None: evidence[pid]=p
    missing=[pid for pid in owned if pid not in evidence]
    if missing:
        raise ValueError('Recent match history is missing for one or more squad players. Refresh later; no speculative plan was generated.')
    squad=[evidence[pid] for pid in owned]
    if Counter(p['position'] for p in squad)!=Counter({1:2,2:5,3:5,4:3}):
        raise ValueError('Published squad has unexpected positional counts.')
    bank=number((picks_data.get('entry_history') or {}).get('bank'))
    club_counts=Counter(p['team'] for p in squad)
    baseline=[choose_lineup(squad,gw) for gw in weeks]
    baseline_score=sum(l['score'] for l in baseline)
    candidates=[]
    for outgoing in squad:
        for incoming in evidence.values():
            if incoming['id'] in owned or incoming['position']!=outgoing['position'] or not incoming['available'] or incoming['samples']<3 or incoming['minutes']<60:
                continue
            if club_counts[incoming['team']] - (incoming['team']==outgoing['team']) >=3:
                continue
            # Public picks don't expose exact selling prices. This is provisional,
            # and explicitly labelled; no invented purchase history or £1.5m cushion.
            cost=number(elements[incoming['id']].get('now_cost'))-number(elements[outgoing['id']].get('now_cost'))
            if cost>bank:
                continue
            trial=[incoming if p['id']==outgoing['id'] else p for p in squad]
            projected=[choose_lineup(trial,gw) for gw in weeks]
            gain=round(sum(l['score'] for l in projected)-baseline_score,2)
            if gain < max(1.0,baseline_score*.02):
                continue
            candidates.append({'out':outgoing['name'],'out_id':outgoing['id'], 'in':incoming['name'],'in_id':incoming['id'],
                               'rating_gain':gain,'price':incoming['price'], 'market_bank_after':round((bank-cost)/10,1),
                               'reason':f"{incoming['ppg']:.1f} recent points/GW; {incoming['minutes']} minutes/fixture; {incoming['consistency']:.0%} of sampled GWs with 4+ points.",
                               'affordability':'Provisional: confirm your selling price and bank in FPL.'})
    candidates.sort(key=lambda c:c['rating_gain'],reverse=True)
    move=candidates[0] if candidates and fts>0 else None
    planned=[evidence[move['in_id']] if move and p['id']==move['out_id'] else p for p in squad]
    lineups=[choose_lineup(planned,gw) for gw in weeks]
    action='Consider transfer' if move else ('Roll / hold' if fts>0 else 'Hold — no free transfers')
    decisions=[]
    for p in squad:
        decision='Consider selling' if move and p['id']==move['out_id'] else ('Monitor' if not p['available'] or p['minutes']<60 or p['samples']<3 else 'Hold')
        decisions.append({**p,'decision':decision})
    return {'start_gw':start_gw,'end_gw':weeks[-1],'fts':fts,'bank':bank/10,
            'action':action,'move':move,'alternatives':candidates[1:3] if move else candidates[:3],
            'lineups':lineups,'players':decisions,'candidate_count':len(evidence)-len(owned),
            'lineup_basis':'Assumes the suggested transfer is made, subject to your budget check.' if move else 'Uses your last published squad.',
            'notice':'Preview: ratings are not predicted FPL points. No points hits recommended. Based on the last published squad; private transfers and exact sale prices are unavailable. Review flags before the deadline.',
            'method':'Last six completed gameweeks: delivered points and 4+ point consistency lead; minutes, starts/60-minute proxy and listed penalty order support them. Fixture difficulty adjusts each fixture by at most 10%; blanks and doubles are counted. Underlying xGI is context only. No eye-test or central-role claims. A single transfer must improve the five-week starting-XI rating by at least 2% (minimum 1 rating unit).',
            'scope':'Bounded shortlist: up to 12 candidates per position plus your squad. Refresh each gameweek; later lineups assume unchanged availability and no further transfers.'}


async def generate_scout(bootstrap,picks_data,fts,start_gw,fetch=public_data):
    owned={p['element'] for p in picks_data.get('picks',[])}
    ids=shortlist(bootstrap.get('elements',[]),owned)
    fixtures=await fetch('fixtures/')
    results=await asyncio.gather(*(fetch(f'element-summary/{pid}/') for pid in sorted(ids)),return_exceptions=True)
    summaries={pid:data for pid,data in zip(sorted(ids),results) if isinstance(data,dict)}
    result=build_plan(bootstrap,fixtures,summaries,picks_data,fts,start_gw)
    result['failed_histories']=sum(isinstance(r,Exception) for r in results)
    return result
