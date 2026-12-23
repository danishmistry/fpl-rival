"""Durable reviewed inputs. PostgreSQL or explicitly configured persistent SQLite."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from engine.scout_inputs import DEFAULT_PATH, load_inputs

class Conflict(Exception):pass
class StoreUnavailable(Exception):pass

def configured():
    return bool(os.environ.get('SCOUT_DATABASE_URL') or os.environ.get('DATABASE_URL') or os.environ.get('SCOUT_DB_PATH'))

@contextmanager
def connection():
    url=os.environ.get('SCOUT_DATABASE_URL') or os.environ.get('DATABASE_URL')
    try:
        if url:
            import psycopg
            conn=psycopg.connect(url,connect_timeout=10)
            mark='%s'
        else:
            path=os.environ.get('SCOUT_DB_PATH')
            if not path or not Path(path).is_absolute():
                raise StoreUnavailable('Configure PostgreSQL or an absolute SCOUT_DB_PATH on a persistent disk.')
            # Never silently create a missing mount directory on the ephemeral filesystem.
            if not Path(path).parent.is_dir():raise StoreUnavailable('Persistent database directory does not exist.')
            conn=sqlite3.connect(path,timeout=10);mark='?'
        try:
            with conn:
                conn.execute('CREATE TABLE IF NOT EXISTS scout_reviewed_inputs (id TEXT PRIMARY KEY, payload TEXT NOT NULL, revision INTEGER NOT NULL)')
                yield conn,mark
        finally:conn.close()
    except (Conflict,StoreUnavailable,ValueError):raise
    except Exception as exc:raise StoreUnavailable('Published-input storage is unavailable; no change was confirmed.') from exc

def document():
    existing={}
    if DEFAULT_PATH.exists():
        if DEFAULT_PATH.stat().st_size>250000:raise StoreUnavailable('Legacy input file is too large.')
        doc=json.loads(DEFAULT_PATH.read_text())
        if not isinstance(doc,dict) or doc.get('schema_version')!=1 or not isinstance(doc.get('items'),list) or len(doc['items'])>100:
            raise StoreUnavailable('Legacy input file is invalid.')
        existing={i['id']:{**i,'revision':0} for i in doc.get('items',[])}
    if configured():
        with connection() as (db,_):
            for pid,payload,revision in db.execute('SELECT id,payload,revision FROM scout_reviewed_inputs').fetchall():
                existing[pid]={**json.loads(payload),'revision':revision}
    return {'schema_version':1,'items':list(existing.values())}

def published_inputs(elements,now=None):
    if not configured():return load_inputs(elements,now=now)
    try:
        return load_inputs(elements,now=now,payload=document())
    except Exception:
        # Do not resurrect a withdrawn file record if database lookup fails.
        return {'items':[],'warnings':['Published news is unavailable. Scout IQ is using numerical evidence only.']}

def save(item,expected):
    if type(expected) is not int or expected<0:raise ValueError('A valid expected revision is required.')
    payload=json.dumps(item,ensure_ascii=False)
    if len(payload.encode())>16000:raise ValueError('Input is too large.')
    with connection() as (db,m):
        if expected==0:
            cursor=db.execute(f'INSERT INTO scout_reviewed_inputs (id,payload,revision) VALUES ({m},{m},1) ON CONFLICT(id) DO NOTHING',(item['id'],payload))
        else:
            cursor=db.execute(f'UPDATE scout_reviewed_inputs SET payload={m},revision=revision+1 WHERE id={m} AND revision={m}',(payload,item['id'],expected))
        if cursor.rowcount!=1:raise Conflict('This item was changed elsewhere. Load the published version before retrying.')
    return {**item,'revision':expected+1}


def news_link():
    if not configured():
        return {"url": "", "updated_at": None, "revision": 0}
    with connection() as (db, _):
        db.execute('CREATE TABLE IF NOT EXISTS scout_news_link (id INTEGER PRIMARY KEY, payload TEXT NOT NULL, revision INTEGER NOT NULL)')
        row = db.execute('SELECT payload,revision FROM scout_news_link WHERE id=1').fetchone()
        return {**json.loads(row[0]), "revision": row[1]} if row else {"url": "", "updated_at": None, "revision": 0}


def save_news_link(url, expected, title="BBC Sport · Team news and press conferences"):
    from datetime import datetime, timezone
    if type(expected) is not int or expected < 0:
        raise ValueError('Reload the current link before saving.')
    item = {"url": url, "title": title, "updated_at": datetime.now(timezone.utc).isoformat()}
    payload = json.dumps(item)
    with connection() as (db, m):
        db.execute('CREATE TABLE IF NOT EXISTS scout_news_link (id INTEGER PRIMARY KEY, payload TEXT NOT NULL, revision INTEGER NOT NULL)')
        if expected == 0:
            cursor = db.execute(f'INSERT INTO scout_news_link (id,payload,revision) VALUES (1,{m},1) ON CONFLICT(id) DO NOTHING', (payload,))
        else:
            cursor = db.execute(f'UPDATE scout_news_link SET payload={m},revision=revision+1 WHERE id=1 AND revision={m}', (payload, expected))
        if cursor.rowcount != 1:
            raise Conflict('The link changed elsewhere. Reload it before saving again.')
    return {**item, "revision": expected + 1}


def _news_links_table(db, mark):
    """Import the old single link once; retain removed rows to prevent resurrection."""
    from datetime import datetime, timezone, timedelta
    db.execute('CREATE TABLE IF NOT EXISTS scout_news_links (id TEXT PRIMARY KEY, payload TEXT NOT NULL, revision INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS scout_news_link (id INTEGER PRIMARY KEY, payload TEXT NOT NULL, revision INTEGER NOT NULL)')
    old = db.execute('SELECT payload FROM scout_news_link WHERE id=1').fetchone()
    if old:
        data = json.loads(old[0])
        item = {**data, 'id': 'legacy-link', 'title': data.get('title') or 'BBC Sport team news',
                'active': bool(data.get('url')), 'expires_at': (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()}
        db.execute(f'INSERT INTO scout_news_links (id,payload,revision) VALUES ({mark},{mark},1) ON CONFLICT(id) DO NOTHING', ('legacy-link', json.dumps(item)))


def news_links(include_inactive=False, now=None):
    from datetime import datetime, timezone
    if not configured():
        return []
    now = now or datetime.now(timezone.utc)
    with connection() as (db, m):
        _news_links_table(db, m)
        items = [{**json.loads(payload), 'revision': revision} for payload, revision in db.execute('SELECT payload,revision FROM scout_news_links').fetchall()]
    if not include_inactive:
        items = [i for i in items if i.get('active') and datetime.fromisoformat(i['expires_at']) > now]
    return sorted(items, key=lambda i: i.get('updated_at') or '', reverse=True)


def save_news_item(item, expected):
    from datetime import datetime, timezone
    if type(expected) is not int or expected < 0:
        raise ValueError('Reload news items before saving.')
    item = {**item, 'updated_at': datetime.now(timezone.utc).isoformat()}
    with connection() as (db, m):
        _news_links_table(db, m)
        if expected == 0:
            cursor = db.execute(f'INSERT INTO scout_news_links (id,payload,revision) VALUES ({m},{m},1) ON CONFLICT(id) DO NOTHING', (item['id'], json.dumps(item)))
        else:
            cursor = db.execute(f'UPDATE scout_news_links SET payload={m},revision=revision+1 WHERE id={m} AND revision={m}', (json.dumps(item), item['id'], expected))
        if cursor.rowcount != 1:
            raise Conflict('This news item changed elsewhere. Reload the list before editing again.')
    return {**item, 'revision': expected + 1}
