"""Reviewed editorial input. Repository deployment is the publication boundary.
No public write endpoint. The separate importer fetches fixed official sources into drafts.
"""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_PATH = Path(__file__).resolve().parent.parent / 'data' / 'scout_inputs.json'
SOURCES = [
 {'id':'fpl_player_news','label':'Official FPL player news','url':'https://fantasy.premierleague.com/','hosts':['fantasy.premierleague.com'],'kinds':['team_news'],'note':'Dated player news from the official FPL API. Confirm the affected gameweek and current status.'},
 {'id':'pl_injuries','label':'Premier League injuries','url':'https://www.premierleague.com/en/latest-player-injuries','hosts':['premierleague.com'],'kinds':['team_news'],'note':'Use the dated player update. Injury details may be dynamically loaded; missing text is not confirmation of fitness.'},
 {'id':'pl_suspensions','label':'Premier League suspensions','url':'https://www.premierleague.com/en/news/4425344','hosts':['premierleague.com'],'kinds':['team_news'],'note':'Separate confirmed suspensions from players close to a ban. Use Monitor for yellow-card risk, not Ruled out. Scope the affected Premier League gameweeks.'},
 {'id':'fpl_podcast','label':'Official FPL podcast','url':'https://www.premierleague.com/en/official-fpl-podcast','hosts':['premierleague.com'],'kinds':['podcast'],'note':'Episode summaries, running orders and embedded audio. A discussion topic is not automatically a recommendation.'},
 {'id':'pl_team_news','label':'Premier League team news','url':'https://www.premierleague.com/en/news/2176502','hosts':['premierleague.com'],'kinds':['team_news'],'note':'Use the dated current team-news article; this link explains coverage.'},
 {'id':'villa','label':'Aston Villa official news','url':'https://www.avfc.co.uk/news/','hosts':['avfc.co.uk'],'kinds':['team_news'],'note':'Written team-news and press-conference key lines.'},
 {'id':'arsenal','label':'Arsenal official news','url':'https://www.arsenal.com/news','hosts':['arsenal.com'],'kinds':['team_news'],'note':'Written press-conference Q&As and team-news updates.'},
 {'id':'liverpool','label':'Liverpool official press conferences','url':'https://www.liverpoolfc.com/news/tag/press-conference','hosts':['liverpoolfc.com'],'kinds':['team_news'],'note':'Written roundups alongside video.'},
 {'id':'city','label':'Manchester City official news','url':'https://www.mancity.com/news/mens','hosts':['mancity.com'],'kinds':['team_news'],'note':'Written summaries; some videos require sign-in. Do not bypass access restrictions.'},
]
ACTIONS = {'podcast':{'recommend','avoid','monitor'},'team_news':{'ruled_out','doubt','available','monitor'}}


def timestamp(value):
    parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Dates must include a timezone.')
    return parsed.astimezone(timezone.utc)


def validate_item(item, elements, now=None):
    now=now or datetime.now(timezone.utc)
    if not isinstance(item,dict):
        raise ValueError('Invalid item')
    source=next((s for s in SOURCES if s['id']==item.get('source_id')),None)
    if source is None or item.get('kind') not in source['kinds']:
        raise ValueError('Unsupported source or source type')
    if not isinstance(item.get('url'),str) or len(item['url'])>2000:
        raise ValueError('Invalid source URL')
    url=urlsplit(item['url'])
    host=(url.hostname or '').lower()
    if url.scheme!='https' or url.username or url.password or url.port not in (None,443) or not any(host==h or host.endswith('.'+h) for h in source['hosts']):
        raise ValueError('Use a direct HTTPS link to the selected official publisher.')
    if item.get('action') not in ACTIONS[item['kind']]:
        raise ValueError('Invalid interpretation')
    pid=item.get('player_id')
    if type(pid) is not int or pid not in elements:
        raise ValueError('Select a current FPL player ID.')
    # Bind to the current roster identity so recycled IDs cannot carry over seasons.
    identity=str(elements[pid].get('code') or f"{elements[pid].get('first_name','')}|{elements[pid].get('second_name','')}|{elements[pid].get('web_name','')}")
    if str(item.get('player_code'))!=identity:
        raise ValueError('Player identity changed; review again against the current roster.')
    if item.get('status') not in ('draft','approved','withdrawn'):
        raise ValueError('Invalid review state')
    for key,limit in [('id',100),('title',180),('summary',600),('conditions',300),('locator',150)]:
        if not isinstance(item.get(key,''),str) or len(item.get(key,''))>limit:
            raise ValueError(f'Invalid {key}')
    if not item.get('id') or not item.get('title','').strip() or not item.get('summary','').strip():
        raise ValueError('ID, title and your short summary are required.')
    if not (type(item.get('gw_from')) is int and type(item.get('gw_to')) is int and 1<=item['gw_from']<=item['gw_to']<=38 and item['gw_to']-item['gw_from']<=4):
        raise ValueError('Choose one to five gameweeks.')
    published=timestamp(item.get('published_at'))
    expires=timestamp(item.get('expires_at'))
    if published>now or expires<=published or expires>published+timedelta(days=14):
        raise ValueError('Publication must be in the past; expiry must be within 14 days of publication.')
    if item['status']=='approved':
        reviewed=timestamp(item.get('reviewed_at'))
        if reviewed<published or reviewed>now or item.get('source_checked') is not True:
            raise ValueError('Approval requires an explicit source check and review date.')
    return {k:item.get(k,'') for k in ('id','source_id','kind','action','url','title','summary','conditions','locator','status','player_id','player_code','published_at','expires_at','gw_from','gw_to','reviewed_at','source_checked')} | {'player_name':elements[pid].get('web_name',''),'source_name':source['label']}


def load_inputs(elements, path=DEFAULT_PATH, now=None, payload=None):
    now=now or datetime.now(timezone.utc)
    result={'items':[],'warnings':[]}
    try:
        if payload is None:
            path=Path(path)
            if not path.exists():return result
            if path.stat().st_size>250000:raise ValueError('Input file exceeds 250 KB.')
            payload=json.loads(path.read_text())
        if payload.get('schema_version')!=1 or not isinstance(payload.get('items'),list):
            raise ValueError('Invalid file schema or more than 100 items.')
        seen=set()
        for raw in payload['items']:
            try:
                item=validate_item(raw,elements,now)
                if item['id'] in seen:
                    raise ValueError('Duplicate item ID')
                seen.add(item['id'])
                if item['status']=='approved' and timestamp(item['expires_at'])>now:
                    result['items'].append(item)
            except (ValueError,TypeError,KeyError,OverflowError):
                result['warnings'].append('A reviewed-input record was invalid and was ignored.')
    except (OSError,ValueError,TypeError,AttributeError):
        result['items']=[]
        result['warnings']=['Reviewed inputs could not be loaded; numerical advice is unchanged.']
    return result


def relevant(items, gw, events, now=None):
    now=now or datetime.now(timezone.utc)
    event=next((e for e in events if e.get('id')==gw),{})
    try:
        effective=max(now,timestamp(event['deadline_time']))
    except (KeyError,ValueError,TypeError):
        effective=now
    return [i for i in items if i['gw_from']<=gw<=i['gw_to'] and timestamp(i['expires_at'])>effective]


def apply_to_player(player, items, events, now=None):
    notes=[i for i in items if i['player_id']==player['id']]
    player['reviewed_inputs']=notes
    for week in player['weeks']:
        active=relevant(notes,week['gw'],events,now)
        news=[i for i in active if i['kind']=='team_news' and i['action']!='monitor']
        # Fitness news cannot clear a separately confirmed suspension.
        actions=set()
        for suspension in (False,True):
            group=[i for i in news if (i['source_id']=='pl_suspensions')==suspension]
            latest=max((timestamp(i['published_at']) for i in group),default=None)
            actions.update(('doubt' if i.get('conditions','').strip() else i['action']) for i in group if timestamp(i['published_at'])==latest)
        ruled_out='ruled_out' in actions
        doubt='doubt' in actions
        avoid=any(i['kind']=='podcast' and i['action']=='avoid' for i in active)
        conditional=any(i['kind']=='podcast' and i['action']=='recommend' and i.get('conditions','').strip() for i in active)
        week['review_ruled_out']=ruled_out
        week['review_caution']=doubt or ('available' in actions and (ruled_out or not player['available']))
        week['review_block_buy']=ruled_out or doubt or avoid or conditional
        if ruled_out:
            week['score']=0.0
    player['score']=round(sum(w['score'] for w in player['weeks']),2)
    return player
