"""Public inputs for an upcoming-gameweek transfer sandbox; never changes scoring."""
from datetime import datetime, timezone
import math


def finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def comparison_inputs(bootstrap, picks, plan, entry_id, source_gw, free_transfers):
    gw = plan.get('start_gw')
    event = next((e for e in bootstrap.get('events', []) if e.get('is_next') and e.get('id') == gw), None)
    if not event or not event.get('deadline_time'):
        return {'available': False, 'reason': 'Upcoming-gameweek points estimates are unavailable. Refresh League to retry.'}
    teams = {t['id']: t.get('short_name') or t.get('name', '') for t in bootstrap.get('teams', [])}
    club_names = {t['id']: t.get('name', '') for t in bootstrap.get('teams', [])}
    club_codes = {t['id']: t.get('code') for t in bootstrap.get('teams', [])}
    players = []
    for p in bootstrap.get('elements', []):
        price = finite(p.get('now_cost'))
        players.append({'id': p['id'], 'name': p.get('web_name', str(p['id'])),
                        'team': p.get('team'), 'club': teams.get(p.get('team'), ''),
                        'club_name': club_names.get(p.get('team'), ''),
                        'club_code': club_codes.get(p.get('team')),
                        'full_name': ' '.join(str(p.get(k) or '') for k in ('first_name', 'second_name')).strip(),
                        'position': p.get('element_type'), 'price': int(price) if price is not None and price >= 0 else None,
                        'points': finite(p.get('ep_next')), 'status': p.get('status', 'a'),
                        'chance': finite(p.get('chance_of_playing_next_round')), 'news': p.get('news') or ''})
    published = sorted(picks.get('picks', []), key=lambda p: p.get('position', 99))
    ids = [p['element'] for p in published]
    captains = [p['element'] for p in published if p.get('is_captain')]
    deputies = [p['element'] for p in published if p.get('is_vice_captain')]
    current_lineup = {
        'xi': [p['element'] for p in published if 1 <= p.get('position', 99) <= 11],
        'captain': captains[0] if len(captains) == 1 else None,
        'vice': deputies[0] if len(deputies) == 1 else None,
    }
    elements = {p['id']: p for p in players}
    if len(ids) != 15 or len(set(ids)) != 15 or any(pid not in elements for pid in ids):
        return {'available': False, 'reason': 'A complete published squad is needed for this comparison.'}
    first = next((s for s in plan.get('steps', []) if s.get('gw') == gw), None)
    if first is None:
        return {'available': False, 'reason': 'The upcoming Scout IQ plan is unavailable.'}
    planned = first.get('lineup') or {}
    scout_lineup = {'xi': [p['id'] for p in planned.get('starting_xi', [])],
                    'captain': planned.get('captain_id'),
                    'vice': planned.get('vice_captain_id')}
    scout_ids = list(ids)
    for move in first.get('moves', []):
        if move['out_id'] not in scout_ids or move['in_id'] in scout_ids or move['in_id'] not in elements:
            return {'available': False, 'reason': 'The Scout IQ transfers could not be compared. Refresh League to retry.'}
        scout_ids[scout_ids.index(move['out_id'])] = move['in_id']
    # Public selling prices are not reliably supplied. Market-price estimates are
    # clearly labelled and can be corrected locally; never claim private access.
    bank = finite((picks.get('entry_history') or {}).get('bank'))
    return {'available': True, 'version': 3, 'entry_id': entry_id, 'gw': gw, 'source_gw': source_gw,
            'deadline': event['deadline_time'], 'fetched_at': datetime.now(timezone.utc).isoformat(),
            'source': 'FPL ep_next', 'players': players, 'current_ids': ids, 'current_lineup': current_lineup, 'scout_ids': scout_ids, 'scout_lineup': scout_lineup,
            'bank': int(bank) if bank is not None and bank >= 0 else None,
            'free_transfers': max(0, min(5, int(free_transfers))),
            'selling_prices': {str(pid): elements[pid]['price'] for pid in ids}}
