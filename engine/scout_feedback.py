"""Anonymous feedback collection only. Never imported by recommendation scoring."""
import hashlib
import json
from datetime import datetime, timezone, timedelta
from uuid import UUID
from engine.scout_store import connection

OPTIONS = {
    'captain': {'verdict': ['sensible', 'unsure', 'disagree'],
                'reason': ['none', 'form', 'minutes', 'fixtures', 'eye_test', 'history', 'other']},
    'eye': {'performance': ['poor', 'average', 'good'], 'factor': ['overall', 'minutes', 'injury', 'sending_off', 'mistake', 'other']},
    'suggestion': {'verdict': ['sensible', 'unsure', 'disagree'],
                   'reason': ['none', 'form', 'minutes', 'fixtures', 'budget', 'team_fit', 'other']},
}


def tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS scout_feedback_targets (id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, expires_at TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS scout_feedback_votes (target_id TEXT NOT NULL, voter TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(target_id,voter))')
    db.execute('CREATE INDEX IF NOT EXISTS scout_feedback_voter_time ON scout_feedback_votes(voter,updated_at)')


def register_many(items):
    """Persist server-generated contexts; matching suggestions share votes across refreshes."""
    ids = []
    with connection() as (db, m):
        tables(db)
        for kind, context, expiry in items:
            payload = json.dumps(context, sort_keys=True, separators=(',', ':'))
            key = hashlib.sha256((kind + payload).encode()).hexdigest()
            db.execute(f'INSERT INTO scout_feedback_targets (id,kind,payload,expires_at) VALUES ({m},{m},{m},{m}) ON CONFLICT(id) DO NOTHING', (key, kind, payload, expiry))
            ids.append(key)
    return ids


def attach_suggestions(plan, bootstrap, entry_id):
    items, moves = [], []
    events = {e['id']: e for e in bootstrap.get('events', [])}
    for step in plan.get('steps', []):
        deadline = events.get(step['gw'], {}).get('deadline_time')
        if not deadline:
            continue
        lineup = step.get('lineup', {})
        captain, vice = lineup.get('captain_id'), lineup.get('vice_captain_id')
        names = {p['id']: p.get('web_name', str(p['id'])) for p in bootstrap.get('elements', [])}
        if captain:
            context = {'version': 1, 'entry_id': entry_id, 'gw': step['gw'], 'deadline': deadline,
                       'source_gw': plan['source_gw'], 'captain_id': captain, 'vice_captain_id': vice,
                       'title': names.get(captain, str(captain)) + ' captain · ' + names.get(vice, 'None') + ' vice-captain',
                       'starting_ids': sorted(p['id'] for p in lineup.get('starting_xi', []))}
            items.append(('captain', context, datetime.fromisoformat(deadline.replace('Z', '+00:00')).isoformat()))
            moves.append(lineup)
        for category in ('moves', 'alternatives'):
            for move in step.get(category, []):
                context = {'version': 1, 'entry_id': entry_id, 'deadline': deadline,
                           'gw': step['gw'], 'out_id': move['out_id'], 'in_id': move['in_id'],
                           'title': move['out'] + ' → ' + move['in'], 'category': category,
                           'source_gw': plan['source_gw'], 'fts_before': step['fts_before'],
                           'bank_before': step['bank_before'],
                           'preceding_moves': [(s['gw'], x['out_id'], x['in_id']) for s in plan['steps'] if s['gw'] <= step['gw'] for x in s.get('moves', [])]}
                items.append(('suggestion', context, datetime.fromisoformat(deadline.replace('Z', '+00:00')).isoformat()))
                moves.append(move)
    if items:
        for move, key in zip(moves, register_many(items)):
            move['feedback_id'] = key


def voter_id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Your feedback session is missing. Please reload the page.')


def _summary(db, m, key, voter=None):
    row = db.execute(f'SELECT kind,payload,expires_at FROM scout_feedback_targets WHERE id={m}', (key,)).fetchone()
    if not row:
        raise ValueError('This feedback item is unavailable. Refresh Scout IQ and try again.')
    kind, payload, expiry = row
    counts = {field: {choice: 0 for choice in choices} for field, choices in OPTIONS[kind].items()}
    own, total = None, 0
    for who, value in db.execute(f'SELECT voter,payload FROM scout_feedback_votes WHERE target_id={m}', (key,)).fetchall():
        vote = json.loads(value)
        total += 1
        for field in counts:
            if vote.get(field) in counts[field]:
                counts[field][vote[field]] += 1
        if who == voter:
            own = vote
    # No browser identifiers or individual responses are exposed publicly.
    return {'id': key, 'kind': kind, 'context': {k:v for k,v in json.loads(payload).items() if k in ('title','gw','kickoff')},
            'counts': counts, 'total': total, 'own': own,
            'closed': datetime.fromisoformat(expiry) <= datetime.now(timezone.utc)}


def summary(key, voter=None):
    with connection() as (db, m):
        tables(db)
        return _summary(db, m, key, voter)


def vote(key, voter, ratings):
    voter = voter_id(voter)
    with connection() as (db, m):
        tables(db)
        current = _summary(db, m, key, voter)
        if current['closed']:
            raise ValueError('Feedback has closed for this item. Refresh Scout IQ for current suggestions.')
        fields = OPTIONS[current['kind']]
        if not isinstance(ratings, dict) or set(ratings) != set(fields) or any(not isinstance(ratings[k], str) or ratings[k] not in choices for k,choices in fields.items()):
            raise ValueError('Please choose an answer for each question.')
        now = datetime.now(timezone.utc)
        recent = db.execute(f'SELECT COUNT(*) FROM scout_feedback_votes WHERE voter={m} AND updated_at>{m}', (voter, (now-timedelta(minutes=10)).isoformat())).fetchone()[0]
        if recent >= 30:
            raise ValueError('You have sent a lot of feedback. Please try again in ten minutes.')
        db.execute(f'INSERT INTO scout_feedback_votes (target_id,voter,payload,updated_at) VALUES ({m},{m},{m},{m}) ON CONFLICT(target_id,voter) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at', (key, voter, json.dumps(ratings), now.isoformat()))
        return _summary(db, m, key, voter)


def review_feedback(kind='', page=1, page_size=50):
    """Publisher-only latest response per browser/item, including closed items."""
    if kind not in ('', 'eye', 'suggestion', 'captain') or type(page) is not int or page < 1:
        raise ValueError('Choose a valid feedback type and page.')
    with connection() as (db, m):
        tables(db)
        where = f' WHERE t.kind={m}' if kind else ''
        params = (kind,) if kind else ()
        join = ' FROM scout_feedback_votes v JOIN scout_feedback_targets t ON t.id=v.target_id'
        total = db.execute('SELECT COUNT(*)' + join + where, params).fetchone()[0]
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = db.execute('SELECT t.kind,t.payload,v.payload,v.updated_at,t.expires_at' + join + where +
                          f' ORDER BY v.updated_at DESC,v.target_id,v.voter LIMIT {m} OFFSET {m}',
                          params + (page_size, (page - 1) * page_size)).fetchall()
        items = []
        for category, context, ratings, updated, expiry in rows:
            context = json.loads(context)
            items.append({'kind': category, 'context': {k:v for k,v in context.items() if k in ('title','gw','kickoff','entry_id','category')},
                          'ratings': json.loads(ratings), 'updated_at': updated,
                          'closed': datetime.fromisoformat(expiry) <= datetime.now(timezone.utc)})
        return {'items': items, 'total': total, 'page': page, 'pages': pages}


def captain_snapshot(entry_id, before):
    """Freeze opinions at capture time; do not export browser identifiers."""
    with connection() as (db, m):
        tables(db)
        rows = db.execute(f"SELECT t.id,t.payload,v.payload,v.updated_at FROM scout_feedback_targets t JOIN scout_feedback_votes v ON t.id=v.target_id WHERE t.kind='captain' AND v.updated_at<={m}", (before,)).fetchall()
    return [{'target_id': key, 'context': json.loads(context), 'ratings': json.loads(ratings), 'updated_at': updated}
            for key, context, ratings, updated in rows if json.loads(context).get('entry_id') == entry_id]
