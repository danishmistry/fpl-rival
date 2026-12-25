"""Ownership context and bounded preferences for Scout only."""
import asyncio
import math
from collections import Counter


def global_ownership(elements):
    result = {}
    for p in elements:
        try:
            value = float(p.get('selected_by_percent'))
            if math.isfinite(value) and 0 <= value <= 100:
                result[p['id']] = value / 100
        except (TypeError, ValueError):
            pass
    return result


async def ownership_context(elements, entry_id, league_id, gw, fetch_page, fetch_picks):
    fallback = (global_ownership(elements), {'source': 'global', 'message': 'Using global ownership; complete mini-league ownership is unavailable.'})
    if not league_id:
        return fallback

    async def collect():
        members = set()
        for page in range(1, 6):
            data = await fetch_page(league_id, page)
            table = data['standings']
            rows = table['results']
            if not rows:
                raise ValueError('Incomplete standings')
            members.update(int(row['entry']) for row in rows)
            if len(members) > 250:
                raise ValueError('League too large')
            if not table.get('has_next'):
                break
        else:
            raise ValueError('Incomplete league')
        if entry_id not in members:
            raise ValueError('Team not found in league')
        members.remove(entry_id)
        if not members:
            raise ValueError('No rivals')
        results = await asyncio.gather(*(fetch_picks(pid, gw) for pid in sorted(members)))
        counts = Counter()
        valid_ids = {p['id'] for p in elements}
        for result in results:
            ids = [p['element'] for p in (result or {}).get('picks', [])]
            if len(ids) != 15 or len(set(ids)) != 15 or not set(ids) <= valid_ids:
                raise ValueError('Incomplete picks')
            counts.update(ids)
        shares = {pid: counts[pid] / len(members) for pid in valid_ids}
        return shares, {'source': 'mini-league', 'league_id': league_id, 'managers': len(members), 'source_gw': gw,
                        'message': f'Using GW{gw} published ownership from {len(members)} rivals in your mini-league.'}
    try:
        return await asyncio.wait_for(collect(), timeout=15)
    except (Exception,):
        return fallback


def order_candidates(candidates, risk, ownership):
    """Preserve Balanced exactly; preferences only reorder competitive valid moves."""
    candidates.sort(key=lambda c: (c['rating_gain'], c['week_gain']), reverse=True)
    if risk == 1 or not candidates:
        return
    best = candidates[0]['rating_gain']
    if risk == 2:
        # Differential-first preview: prefer <=10% ownership only among moves
        # retaining at least half the strongest eligible improvement. All normal
        # transfer eligibility checks have already run before this ordering.
        def adventurous_rank(move):
            share = ownership.get(move['in_id'])
            differential = share is not None and share <= .1
            return (move['rating_gain'] >= best * .5, differential,
                    move['rating_gain'], move['week_gain'])
        candidates.sort(key=adventurous_rank, reverse=True)
        return
    def rank(move):
        share = ownership.get(move['in_id'])
        # Missing ownership is neutral, never assumed zero-owned.
        preference = .5 if share is None else (share if risk == 0 else 1-share)
        competitive = move['rating_gain'] >= best * .85
        return (competitive, move['rating_gain'] * (1 + .25 * preference), move['week_gain'])
    candidates.sort(key=rank, reverse=True)
