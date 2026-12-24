#!/usr/bin/env python3
"""Standalone archive client. Python 3.10+; no ChatGPT or third-party packages."""
import argparse
import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


def request(url, token=None, post=False):
    headers = {'Accept': 'application/json', 'User-Agent': 'FPL-Rival-Archive/1.0'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = Request(url, headers=headers, method='POST' if post else 'GET')
    with urlopen(req, timeout=240) as response:
        return json.load(response)


def original_xi(picks):
    ids = {p['element'] for p in picks['picks'] if p['position'] <= 11}
    for sub in picks.get('automatic_subs', []):
        ids.discard(sub['element_in'])
        ids.add(sub['element_out'])
    return ids


def extra_points(choice, xi, stats, multiplier):
    cap, vice = choice.get('captain_id'), choice.get('vice_captain_id')
    if cap not in xi or vice not in xi or cap == vice:
        return None, 'Captain or vice was not in your actual deadline starting eleven'
    if cap not in stats or vice not in stats:
        return None, 'Result data missing'
    chosen = cap if stats[cap].get('minutes', 0) > 0 else vice
    extra = stats[chosen]['total_points'] * (multiplier-1) if stats[chosen].get('minutes', 0) > 0 else 0
    return extra, 'Comparable' + ('; vice used' if chosen == vice else '')


def score(snapshot, fetch=request):
    """Outcomes only; never rerank using results. Keep source horizon explicit."""
    root = 'https://fantasy.premierleague.com/api/'
    events = {e['id']: e for e in fetch(root+'bootstrap-static/')['events']}
    archived_season = snapshot['inputs']['bootstrap']['events'][0]['deadline_time']
    if events.get(1, {}).get('deadline_time') != archived_season:
        raise ValueError('FPL is serving a different season. Use your saved result exports instead.')
    if datetime.fromisoformat(snapshot['captured_at']) >= datetime.fromisoformat(snapshot['deadline']):
        raise ValueError('Snapshot was not captured before the deadline.')
    names = {p['id']: p['web_name'] for p in snapshot['inputs']['bootstrap']['elements']}
    rows = []
    for compared in snapshot['comparisons']:
        gw = compared['gw']
        if not events.get(gw, {}).get('finished'):
            continue
        picks = fetch(root+f'entry/{snapshot["entry_id"]}/event/{gw}/picks/')
        live = fetch(root+f'event/{gw}/live/')
        stats = {p['id']: p['stats'] for p in live['elements']}
        xi = original_xi(picks)
        if any(p['element'] not in stats for p in picks['picks']):
            raise ValueError(f'Incomplete results for GW{gw}')
        base = sum(stats[p['element']]['total_points'] * p['multiplier'] for p in picks['picks'])
        if base != picks['entry_history']['points']:
            raise ValueError(f'GW{gw} results do not reconcile with official points; retry after corrections.')
        actual_extra = sum(stats[p['element']]['total_points'] * max(0,p['multiplier']-1) for p in picks['picks'])
        multiplier = 3 if picks.get('active_chip') == '3xc' else 2
        actual_cap = next(p['element'] for p in picks['picks'] if p['is_captain'])
        actual_vice = next(p['element'] for p in picks['picks'] if p['is_vice_captain'])
        for variant in ('live', 'current', 'season'):
            choice = compared[variant]
            extra, status = extra_points(choice, xi, stats, multiplier)
            rows.append({'snapshot_id': snapshot['id'], 'captured_at': snapshot['captured_at'], 'origin_gw': snapshot['gw'],
                         'gw': gw, 'horizon': gw-snapshot['gw']+1, 'variant': variant,
                         'captain': names.get(choice.get('captain_id'), 'None'), 'vice': names.get(choice.get('vice_captain_id'), 'None'),
                         'actual_captain': names.get(actual_cap, actual_cap), 'actual_vice': names.get(actual_vice, actual_vice),
                         'chip': picks.get('active_chip') or '', 'actual_extra_captain_points': actual_extra,
                         'model_extra_captain_points': extra, 'difference': extra-actual_extra if extra is not None else None,
                         'actual_team_points': base, 'model_team_points': base-actual_extra+extra if extra is not None else None,
                         'transfer_cost': picks['entry_history'].get('event_transfers_cost', 0), 'status': status})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['capture', 'list', 'download', 'export-all', 'score', 'score-all'])
    parser.add_argument('--entry', type=int, default=int(os.getenv('FPL_ENTRY_ID', '1002397')))
    parser.add_argument('--url', default=os.getenv('FPL_RIVAL_URL', 'https://fpl-rival.onrender.com'))
    parser.add_argument('--id', help='Archive ID for download')
    parser.add_argument('--file', help='Downloaded JSON snapshot for scoring')
    parser.add_argument('--out', default='scout-archives', help='Local output directory')
    parser.add_argument('--force', action='store_true', help='Allow capture outside 24h window, never after deadline')
    args = parser.parse_args()
    folder = Path(args.out); folder.mkdir(parents=True, exist_ok=True)
    if args.command == 'score-all':
        latest = {}
        for path in folder.glob('*.json'):
            snap = json.loads(path.read_text(encoding='utf-8'))
            if snap.get('schema_version') != 1 or snap.get('entry_id') != args.entry:
                continue
            if datetime.fromisoformat(snap['captured_at']) >= datetime.fromisoformat(snap['deadline']):
                raise ValueError('A snapshot was not captured before its deadline')
            season = snap['inputs']['bootstrap']['events'][0]['deadline_time']
            key = (season, snap['gw'])
            if key not in latest or snap['captured_at'] > latest[key]['captured_at']:
                latest[key] = snap
        rows = []
        for snapshot in latest.values():
            # Only the first week: one pre-deadline decision per GW, selected by time, never by result.
            first = dict(snapshot, comparisons=[r for r in snapshot['comparisons'] if r['gw'] == snapshot['gw']])
            rows.extend(score(first))
        if not rows:
            print('No completed archived gameweeks found.'); return
        path = folder/'captain-comparison.csv'
        with path.open('w', newline='', encoding='utf-8-sig') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        print(f'Saved {path}. One latest pre-deadline snapshot per gameweek; excluded cases have blank model points.')
        common = set.intersection(*[{r['snapshot_id'] for r in rows if r['variant']==v and r['difference'] is not None} for v in ('live','current','season')])
        print(f'Fair comparison: {len(common)} weeks comparable for all three approaches.')
        for variant in ('live','current','season'):
            comparable=[r for r in rows if r['variant']==variant and r['difference'] is not None and r['snapshot_id'] in common]
            print(f'{variant}: {len(comparable)} comparable weeks; captain-point difference vs your choices: {sum(r["difference"] for r in comparable):+d}')
        return
    if args.command == 'score':
        if not args.file:
            parser.error('--file is required for score')
        snapshot = json.loads(Path(args.file).read_text(encoding='utf-8'))
        rows = score(snapshot)
        if not rows:
            print('No completed gameweeks to score yet.'); return
        path = folder / (snapshot['id'] + '-results.csv')
        with path.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
        print(f'Saved {path}. Compare the same horizon; do not sum overlapping snapshots.'); return
    token = os.getenv('SCOUT_ADMIN_TOKEN', '').strip()
    if len(token) < 32:
        parser.error('Set SCOUT_ADMIN_TOKEN in your environment (never put it in the script).')
    parsed = urlsplit(args.url)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        parser.error('--url must be your trusted HTTPS app origin')
    base = args.url.rstrip('/') + '/api/scout/archive'
    if args.command == 'capture':
        result = request(base+'/capture?'+urlencode({'entry_id': args.entry, 'force': str(args.force).lower()}), token, True)
        print(json.dumps(result)); return
    if args.command == 'download':
        if not args.id: parser.error('--id is required')
        ids = [args.id]
    else:
        records = []; page = 1
        while True:
            data = request(base+'?'+urlencode({'entry_id': args.entry, 'page': page}), token)
            records.extend(data['items'])
            if page >= data['pages']: break
            page += 1
        if args.command == 'list':
            print(json.dumps(records, indent=2)); return
        ids = [r['id'] for r in records]
    for key in ids:
        if len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
            parser.error('Invalid archive ID')
        path = folder/(key+'.json')
        if path.exists():
            print(f'Already downloaded: {path}'); continue
        data = request(base+'/'+key, token)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'Saved {path}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Do not print headers, credentials or the full request.
        message = str(exc) if type(exc) is ValueError else 'Check the app, publisher key, data files and database, then retry.'
        print(f'Archive failed ({type(exc).__name__}): {message}', file=sys.stderr)
        sys.exit(1)
