"""Read-only player charts, independent of recommendation and rival models."""
import math


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def catalogue(bootstrap):
    teams = {t['id']: t for t in bootstrap.get('teams', [])}
    return [{'id': p['id'], 'name': p.get('web_name', ''),
             'full_name': ' '.join(str(p.get(k) or '') for k in ('first_name', 'second_name')),
             'club': teams.get(p.get('team'), {}).get('name', ''),
             'club_code': teams.get(p.get('team'), {}).get('code'),
             'position': p.get('element_type'), 'price': number(p.get('now_cost')),
             'form': number(p.get('form'))} for p in bootstrap.get('elements', [])]


def outlook(bootstrap, fixtures, player, summary):
    completed = {e['id'] for e in bootstrap.get('events', []) if e.get('finished')}
    past = sorted(completed)[-10:]
    upcoming = next((e['id'] for e in bootstrap.get('events', []) if e.get('is_next')), None)
    future = list(range(upcoming, min(39, upcoming + 5))) if upcoming else []
    teams = {t['id']: t.get('short_name', t.get('name', '')) for t in bootstrap.get('teams', [])}
    history = summary.get('history', [])
    rows = [r for r in history if r.get('round') in completed]
    def fixture_label(f):
        home = f.get('team_h') == player['team']
        return {'opponent': teams.get(f.get('team_a' if home else 'team_h'), '?'),
                'venue': 'H' if home else 'A',
                'fdr': number(f.get('team_h_difficulty' if home else 'team_a_difficulty'))}
    def scheduled(gw):
        return [f for f in fixtures if f.get('event') == gw and player['team'] in (f.get('team_h'), f.get('team_a'))]
    historical = []
    first = min((r.get('round', 99) for r in rows), default=99)
    for gw in past:
        matches = [r for r in rows if r.get('round') == gw]
        def total(key):
            values = [number(r.get(key)) for r in matches]
            return sum(values) if values and all(v is not None for v in values) else (0 if not scheduled(gw) and gw >= first else None)
        points, minutes = total('total_points'), total('minutes')
        # Use the player's historical opponents, not their current club after a transfer.
        labels = [{'opponent': teams.get(r.get('opponent_team'), '?'), 'venue': 'H' if r.get('was_home') else 'A'} for r in matches]
        historical.append({'gw': gw, 'points': points, 'minutes': minutes, 'fixtures': labels, 'trend': None})
        window = historical[-3:]
        if len(window) == 3 and all(r['points'] is not None for r in window):
            historical[-1]['trend'] = round(sum(r['points'] for r in window) / 3, 2)
    valid = [r for r in rows if number(r.get('minutes')) is not None and number(r.get('total_points')) is not None]
    recent_gws = set(sorted(completed)[-6:])
    recent = [r for r in valid if r.get('round') in recent_gws]
    season_minutes = sum(number(r['minutes']) for r in valid)
    recent_minutes = sum(number(r['minutes']) for r in recent)
    base = None
    if len(valid) >= 3 and len(recent) >= 3 and season_minutes >= 180 and recent_minutes > 0:
        season_rate = sum(number(r['total_points']) for r in valid) / season_minutes * 90
        recent_rate = sum(number(r['total_points']) for r in recent) / recent_minutes * 90
        # Bound recent influence; availability is accounted for separately.
        bound = max(abs(season_rate) * .2, .5)
        rate = season_rate + max(-bound, min(bound, (recent_rate-season_rate)*.25))
        minutes = min(90, recent_minutes / len(recent))
        base = rate * minutes / 90
    chance = number(player.get('chance_of_playing_next_round'))
    availability = 0 if player.get('status') in ('i', 's', 'u') else (max(0, min(100, chance))/100 if chance is not None else 1)
    forecast = []
    for gw in future:
        matches = [fixture_label(f) for f in scheduled(gw)]
        value = 0 if not matches else None
        if matches and base is not None and all(m['fdr'] is not None for m in matches):
            value = round(sum(base * max(.8, min(1.2, 1+(3-m['fdr'])*.08)) * availability for m in matches), 2)
        forecast.append({'gw': gw, 'points': value, 'fixtures': matches})
    return {'id': player['id'], 'history': historical, 'forecast': forecast,
            'notice': 'Experimental points outlook, not FPL form or Scout ratings. Current playing time and availability are assumed to continue; later weeks are provisional.',
            'availability': player.get('news') or '', 'limited_data': base is None}
