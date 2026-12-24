"""Private, append-only pre-deadline research. Not used by live recommendations."""
import asyncio
import base64
import copy
import hashlib
import json
import re
import zlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from engine import scout
from engine.scout_inputs import load_inputs, relevant
from engine.scout_store import connection, document
from engine.scout_feedback import captain_snapshot

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[1]
_CAPTURE_LOCK = asyncio.Lock()


def now():
    return datetime.now(UTC)


def parse(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS scout_captain_archives (id TEXT PRIMARY KEY, entry_id INTEGER NOT NULL, gw INTEGER NOT NULL, captured_at TEXT NOT NULL, deadline TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT NOT NULL)')
    db.execute('CREATE INDEX IF NOT EXISTS scout_archive_entry_time ON scout_captain_archives(entry_id,captured_at)')


def save(snapshot):
    raw = json.dumps(json.loads(json.dumps(snapshot, allow_nan=False)), sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if len(raw) > 30_000_000:
        raise ValueError('Snapshot exceeds the archive size limit.')
    digest = hashlib.sha256(raw).hexdigest()
    payload = base64.b64encode(zlib.compress(raw, 9)).decode()
    with connection() as (db, m):
        tables(db)
        # Check again at the write boundary. Late work must never become a pre-deadline snapshot.
        if now() >= parse(snapshot['deadline']):
            raise ValueError('Deadline passed during capture; nothing was archived.')
        cursor = db.execute(f'INSERT INTO scout_captain_archives (id,entry_id,gw,captured_at,deadline,digest,payload) VALUES ({m},{m},{m},{m},{m},{m},{m}) ON CONFLICT(id) DO NOTHING',
                            (snapshot['id'], snapshot['entry_id'], snapshot['gw'], snapshot['captured_at'], snapshot['deadline'], digest, payload))
        created = cursor.rowcount == 1
    return {'status': 'saved' if created else 'already_saved', 'id': snapshot['id'], 'gw': snapshot['gw']}


def listing(entry_id, page=1):
    with connection() as (db, m):
        tables(db)
        total = db.execute(f'SELECT COUNT(*) FROM scout_captain_archives WHERE entry_id={m}', (entry_id,)).fetchone()[0]
        rows = db.execute(f'SELECT id,gw,captured_at,deadline,digest FROM scout_captain_archives WHERE entry_id={m} ORDER BY captured_at DESC,id LIMIT 50 OFFSET {m}', (entry_id, (page-1)*50)).fetchall()
    return {'items': [dict(zip(('id', 'gw', 'captured_at', 'deadline', 'sha256'), r)) for r in rows], 'page': page, 'pages': max(1,(total+49)//50), 'total': total}


def download(key):
    with connection() as (db, m):
        tables(db)
        row = db.execute(f'SELECT payload,digest FROM scout_captain_archives WHERE id={m}', (key,)).fetchone()
    if not row:
        raise ValueError('Archive not found.')
    raw = zlib.decompress(base64.b64decode(row[0]))
    if hashlib.sha256(raw).hexdigest() != row[1]:
        raise ValueError('Archive integrity check failed.')
    return json.loads(raw)


async def fresh(path):
    if not re.fullmatch(r'(bootstrap-static/|fixtures/|element-summary/[1-9][0-9]*/|entry/[1-9][0-9]*/(history/|transfers/|event/[1-9][0-9]*/picks/))', path):
        raise ValueError('Unsupported archive data path.')
    def read():
        req = Request('https://fantasy.premierleague.com/api/' + path,
                      headers={'Accept': 'application/json', 'User-Agent': 'FPL-Rival-Archive/1.0', 'Cache-Control': 'no-cache'})
        with urlopen(req, timeout=25) as response:
            return json.load(response)
    return await asyncio.to_thread(read)


def comparisons(plan, bootstrap, summaries, history, last):
    elements = {p['id']: p for p in bootstrap['elements']}
    completed = set(sorted(e['id'] for e in bootstrap['events'] if e.get('finished') and e['id'] < plan['start_gw'])[-6:])
    result = []
    for step in plan['steps']:
        row = {'gw': step['gw'], 'live': {k: step['lineup'].get(k) for k in ('captain_id', 'vice_captain_id')}}
        for mode in ('current', 'season'):
            line = copy.deepcopy(step['lineup'])
            scout.apply_planned_captaincy(line, step['players'], elements, summaries, completed, history, last,
                                         form_mode=mode, include_ranking=True)
            row[mode] = {k: line.get(k) for k in ('captain_id', 'vice_captain_id', 'ranking')}
        result.append(row)
    return result


async def capture(entry_id, calc_fts, force=False, fetch=fresh):
    if type(entry_id) is not int or entry_id <= 0:
        raise ValueError('Use a positive FPL entry ID.')
    # One capture per process at a time; SQL uniqueness also protects multiple workers.
    async with _CAPTURE_LOCK:
        return await _capture(entry_id, calc_fts, force, fetch)


async def _capture(entry_id, calc_fts, force, fetch):
    started = now()
    reads = []
    sem = asyncio.Semaphore(4)
    async def get(path):
        async with sem:
            data = await fetch(path)
            reads.append({'path': path, 'received_at': now().isoformat()})
            return data
    bootstrap = await get('bootstrap-static/')
    event = next((e for e in bootstrap['events'] if e.get('is_next')), None)
    if not event:
        return {'status': 'skipped', 'reason': 'No upcoming gameweek.'}
    deadline = parse(event['deadline_time'])
    if now() >= deadline:
        raise ValueError('The upcoming deadline has passed; no archive was saved.')
    if not force and (deadline-now()).total_seconds() > 86400:
        return {'status': 'skipped', 'reason': 'Outside the final 24 hours before the deadline.'}
    current = next((e['id'] for e in bootstrap['events'] if e.get('is_current')), None)
    current = current or max((e['id'] for e in bootstrap['events'] if e.get('finished')), default=0)
    if not current or current >= event['id']:
        raise ValueError('No preceding published squad is available.')
    hour = started.replace(minute=0, second=0, microsecond=0).isoformat()
    key = hashlib.sha256(f'{entry_id}|{event["id"]}|{deadline.isoformat()}|{hour}'.encode()).hexdigest()
    with connection() as (db, m):
        tables(db)
        if db.execute(f'SELECT id FROM scout_captain_archives WHERE id={m}', (key,)).fetchone():
            return {'status': 'already_saved', 'id': key, 'gw': event['id']}
    history, transfers, fixtures = await asyncio.gather(get(f'entry/{entry_id}/history/'), get(f'entry/{entry_id}/transfers/'), get('fixtures/'))
    weeks = list(range(max(1, current-5), current+1))
    pick_rows = await asyncio.gather(*(get(f'entry/{entry_id}/event/{gw}/picks/') for gw in weeks))
    picks_by_gw = dict(zip(weeks, pick_rows))
    picks = picks_by_gw[current]
    if picks.get('active_chip') == 'freehit':
        raise ValueError('Latest published squad is a temporary Free Hit team; archive skipped.')
    preferences = {'_samples': 0, '_vice_counts': {}}
    last = None
    for gw in weeks:
        rows = picks_by_gw[gw].get('picks', [])
        cap = next((p['element'] for p in rows if p.get('is_captain')), None)
        vice = next((p['element'] for p in rows if p.get('is_vice_captain')), None)
        if rows:
            preferences['_samples'] += 1
        if cap is not None:
            preferences[cap] = preferences.get(cap, 0) + 1
        if vice is not None:
            preferences['_vice_counts'][vice] = preferences['_vice_counts'].get(vice, 0) + 1
        if gw == current:
            last = cap
            preferences['_last_vice_id'] = vice
    reviewed_document = await asyncio.to_thread(document)
    reviewed_at = now()
    reviewed = load_inputs({p['id']: p for p in bootstrap['elements']}, now=reviewed_at, payload=reviewed_document)
    active = {i['id']: i for gw in range(event['id'], min(38,event['id']+4)+1)
              for i in relevant(reviewed['items'], gw, bootstrap['events'], reviewed_at)}
    ids = scout.shortlist(bootstrap['elements'], {p['element'] for p in picks['picks']})
    ids.update(i['player_id'] for i in active.values() if i['action'] == 'recommend')
    summaries = dict(zip(sorted(ids), await asyncio.gather(*(get(f'element-summary/{pid}/') for pid in sorted(ids)))))
    fts = calc_fts(history.get('chips', []), transfers, target_gw=event['id'])
    model_at = now()
    plan = await asyncio.to_thread(scout.build_plan, bootstrap, fixtures, summaries, picks, fts, event['id'], list(active.values()), model_at, preferences, last)
    compared = comparisons(plan, bootstrap, summaries, preferences, last)
    feedback_at = now().isoformat()
    feedback = await asyncio.to_thread(captain_snapshot, entry_id, feedback_at)
    # Detect a deadline correction during collection.
    checked = await get('bootstrap-static/')
    checked_event = next((e for e in checked['events'] if e['id'] == event['id']), {})
    if checked_event.get('deadline_time') != event['deadline_time'] or not checked_event.get('is_next'):
        raise ValueError('Gameweek or deadline changed during capture. Retry with fresh data.')
    sources = {}
    for name in ('engine/scout.py', 'engine/scout_inputs.py', 'engine/free_transfers.py', 'engine/scout_archive.py'):
        text = (ROOT/name).read_text()
        sources[name] = {'sha256': hashlib.sha256(text.encode()).hexdigest(), 'text': text}
    snapshot = {'schema_version': 1, 'experiment': 'captain-current-vs-season-cap10-v1', 'id': key,
                'entry_id': entry_id, 'gw': event['id'], 'deadline': deadline.isoformat(),
                'started_at': started.isoformat(), 'captured_at': now().isoformat(), 'model_at': model_at.isoformat(),
                'reads': reads, 'reviewed_at': reviewed_at.isoformat(), 'feedback_at': feedback_at,
                'inputs': {'bootstrap': bootstrap, 'fixtures': fixtures, 'summaries': summaries,
                           'entry_history': history, 'transfers': transfers, 'picks_by_gw': picks_by_gw,
                           'source_gw': current, 'free_transfers': fts, 'captain_history': preferences,
                           'last_captain_id': last, 'reviewed_document': reviewed_document, 'active_reviewed_inputs': list(active.values())},
                'live_plan': plan, 'comparisons': compared, 'captain_feedback': feedback, 'model_sources': sources,
                'limitations': ['Public squad is the last published squad, not private upcoming picks.',
                                'Current and season are heuristic shadow rankings even for the next gameweek; live may use ep_next.',
                                'Capture receipt times are local; upstream FPL data can lag.',
                                'Forecasts for later weeks are frozen forecasts, not new pre-deadline captures for those weeks.']}
    return await asyncio.to_thread(save, snapshot)
