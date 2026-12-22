"""Bounded, read-only official-source importer. Every result is an unapproved draft."""
import asyncio
import copy
import hashlib
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlsplit
from engine.scout_inputs import SOURCES

IMPORT_IDS=('pl_injuries','pl_suspensions','fpl_podcast')
MAX_BYTES=2_000_000
_CACHE={}
_LOCK=asyncio.Lock()
TTL=900


def normal(text):
    return re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKD',str(text)).encode('ascii','ignore').decode().lower()).strip()


def identity(p):
    return str(p.get('code') or f"{p.get('first_name','')}|{p.get('second_name','')}|{p.get('web_name','')}")


def allowed_url(url):
    u=urlsplit(url)
    return u.scheme=='https' and u.hostname=='www.premierleague.com' and not u.username and not u.password and u.port in (None,443) and (u.path in ('/en/latest-player-injuries','/en/official-fpl-podcast') or re.fullmatch(r'/en/news/\d+',u.path)) and not u.query


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not allowed_url(newurl):
            raise ValueError('Redirect outside supported official pages')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def download(url):
    if not allowed_url(url):
        raise ValueError('Unsupported source URL')
    req=Request(url,headers={'User-Agent':'ScoutIQ/1.0 (official-source review importer)','Accept':'text/html'})
    with build_opener(SafeRedirect()).open(req,timeout=12) as r:
        if 'html' not in r.headers.get('Content-Type','').lower():
            raise ValueError('Source did not return HTML')
        body=r.read(MAX_BYTES+1)
        if len(body)>MAX_BYTES:
            raise ValueError('Source exceeds size limit')
        return body.decode('utf-8',errors='replace')


class Article(HTMLParser):
    """Only article text, paragraphs, headings and table rows; excludes page chrome."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_article=False;self.skip=0;self.block=None;self.parts=[]
        self.blocks=[];self.heading='';self.title='';self.dates=[];self.article_id=None;self.row=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='article':
            self.in_article=True;self.article_id=a.get('data-article-id')
        if not self.in_article:return
        if tag in ('script','style','nav','aside'):self.skip+=1
        if self.skip:return
        if tag=='time':self.dates.append(a.get('datetime',''))
        if tag=='tr':self.row=[]
        if tag in ('p','li','h1','h2','h3','h4','h5','h6','td','th'):
            self.block=tag;self.parts=[]
        if tag=='br':self.parts.append(' ')
    def handle_data(self,data):
        if self.in_article and not self.skip and self.block:self.parts.append(data)
    def handle_endtag(self,tag):
        if tag in ('script','style','nav','aside') and self.skip:self.skip-=1
        if tag=='article':self.in_article=False
        if self.skip:return
        if tag==self.block:
            text=' '.join(''.join(self.parts).split())
            if text:
                if tag.startswith('h'):
                    self.heading=text
                    if tag=='h1':self.title=text
                if tag in ('td','th') and self.row is not None:self.row.append(text)
                elif tag not in ('td','th'):self.blocks.append({'text':text,'heading':self.heading,'tag':tag})
            self.block=None;self.parts=[]
        if tag=='tr' and self.row:
            self.blocks.append({'text':' | '.join(self.row),'cells':self.row,'heading':self.heading,'tag':'tr'})
            self.row=None


def date_value(text):
    text=text.strip()
    try:
        d=datetime.fromisoformat(text.replace('Z','+00:00'))
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    except ValueError:pass
    for fmt in ('%d %b %Y','%d %B %Y'):
        try:return datetime.strptime(text,fmt).replace(tzinfo=timezone.utc)
        except ValueError:pass
    return None


def publication(article):
    # Prefer a full explicit update date over the original publication date.
    for b in article.blocks:
        if re.search(r'last updated',b['text'],re.I):
            m=re.search(r'(\d{1,2} [A-Za-z]+\s+20\d{2})',b['text'])
            if m:
                d=date_value(m.group(1))
                if d:return d
    return next((d for d in (date_value(s) for s in article.dates) if d),None)


def matches(text,players,club=None,teams=None):
    text=' '+normal(text)+' ';hits=[]
    for p in players:
        aliases={normal(p.get('web_name','')),normal(f"{p.get('first_name','')} {p.get('second_name','')}")}
        aliases={a for a in aliases if len(a)>=4}
        if club and teams and normal(club)!=normal(teams.get(p.get('team'),'')):continue
        for alias in aliases:
            for m in re.finditer(r'(?<![a-z0-9])'+re.escape(alias)+r'(?![a-z0-9])',text):
                hits.append((p,m.start(),m.end()))
    # A mention of Lewis-Potter should not also match the shorter name Lewis.
    best=[h for h in hits if not any(other[0]['id']!=h[0]['id'] and other[1]<=h[1] and other[2]>=h[2] and other[2]-other[1]>h[2]-h[1] for other in hits)]
    return list({h[0]['id']:h[0] for h in best}.values())


def make_draft(source,text,players,gw,now,published=None,title=None,cells=None,heading='',teams=None,url=None):
    candidates=matches(cells[0] if cells else text,players,cells[1] if cells and len(cells)>1 else None,teams)
    if not candidates:return None
    warnings=[]
    # Paragraphs mentioning several players require explicit selection, never first-match guessing.
    player=candidates[0] if len(candidates)==1 else None
    if player is None:warnings.append('Several players mentioned. Select the player this interpretation applies to.')
    action='monitor';end=gw;start=gw
    low=text.lower()
    if source['id']=='pl_suspensions' and cells:
        if 'close to' not in heading.lower() and 'suspended' in heading.lower():
            m=re.search(r'GW\s*(\d{1,2})(?:\s*[-–]\s*(?:GW\s*)?(\d{1,2}))?',cells[-1],re.I)
            if m:
                start=int(m[1]);end=int(m[2] or m[1]);action='ruled_out'
            else:warnings.append('Check the affected Premier League gameweek; ban scope was not parsed.')
        else:action='monitor'
    elif source['kinds'][0]=='podcast':
        # Conservative explicit-language matching; questions and conditions are not endorsements.
        if '?' not in text and not re.search(r'\b(if|could|might|whether|not|avoid|against|don.t|wouldn.t)\b',low) and re.search(r'\b(recommend|recommended|should buy|should sign|buy now)\b',low) and player:
            action='recommend'
        warnings.append('Written podcast summary only. Verify the audio before treating a discussion as a recommendation.')
    elif player:
        if re.search(r'\b(ruled out|will miss|unavailable)\b',low) and not re.search(r'\b(not|if|could|might|unless)\b',low):action='ruled_out'
        elif re.search(r'\b(doubt|doubtful|assessment|assessed|late test|injury|injured)\b',low):action='doubt'
    if not published:warnings.append('Publication date unavailable. Check the source and enter its date before approval.')
    elif now-published>timedelta(days=14):warnings.append('Source is older than 14 days. Do not approve without a fresh report.')
    elif published>now:warnings.append('Source date is in the future; check it before approval.')
    if not 1<=start<=end<=38 or end-start>4:
        start=end=gw;action='monitor';warnings.append('Gameweek scope needs review.')
    if end<gw:warnings.append('This report refers to a past gameweek.')
    expiry=published+timedelta(days=14) if published else None
    # Source content changes produce a new draft rather than modifying an approved record.
    token='|'.join([source['id'],url or source['url'],str(player['id'] if player else [p['id'] for p in candidates]),text,str(published)])
    key=hashlib.sha256(token.encode()).hexdigest()[:24]
    excerpt=' '.join(text.split()[:24])
    summary=(f"Official suspension table lists {player['web_name']} as suspended for GW{start}"+(f'–{end}' if end!=start else '')+'.') if action=='ruled_out' and source['id']=='pl_suspensions' and player else (f"Official source discusses {player['web_name'] if player else 'these players'}; suggested interpretation: {action.replace('_',' ')}. Review the source context.")
    return {'id':'import-'+key,'import_key':key,'source_id':source['id'],'kind':source['kinds'][0],'action':action,
            'url':url or source['url'],'title':(title or source['label'])[:180],'summary':summary[:600],
            'conditions':'','locator':heading[:150] or 'Written source summary','status':'draft',
            'player_id':player['id'] if player else None,'player_code':identity(player) if player else '',
            'player_name':player['web_name'] if player else 'Player match needs review',
            'player_candidates':[{'id':p['id'],'name':p['web_name']} for p in candidates],
            'published_at':published.isoformat() if published else '', 'expires_at':expiry.isoformat() if expiry else '',
            'gw_from':start,'gw_to':end,'reviewed_at':'','source_checked':False,
            'source_excerpt':excerpt,'fetched_at':now.isoformat(),'import_warnings':warnings}


def parse_page(html,source,players,gw,now,teams=None,url=None):
    a=Article();a.feed(html)
    date=publication(a);drafts=[]
    source_gw=gw
    if source['id']=='fpl_podcast':
        match=re.search(r'\b(?:Gameweek|GW)\s*(\d{1,2})\b',' '.join(b['text'] for b in a.blocks[:3]),re.I)
        if match and 1<=int(match[1])<=38:source_gw=int(match[1])
    for b in a.blocks:
        if source['id']=='fpl_podcast' and b['heading'].lower()=='podcast presenters':break
        if source['id']=='pl_suspensions' and b['tag']!='tr':continue
        if b['tag'].startswith('h'):continue
        d=make_draft(source,b['text'],players,source_gw,now,date,a.title or source['label'],b.get('cells'),b['heading'],teams,url)
        if d:
            if d['gw_to']<gw:d['import_warnings'].append('Episode/report refers to an earlier gameweek. Confirm relevance before changing its scope.')
            drafts.append(d)
    return drafts,a


def fpl_news(bootstrap,gw,now):
    source=next(s for s in SOURCES if s['id']=='fpl_player_news');drafts=[]
    for p in bootstrap.get('elements',[]):
        news=(p.get('news') or '').strip()
        if not news:continue
        published=date_value(p.get('news_added') or '')
        if not published or published>now or now-published>timedelta(days=14):continue
        # API gives exact player linkage, independent of surname ambiguity.
        d=make_draft(source,f"{p['web_name']}: {news}",[p],gw,now,published,'Official FPL player news',heading='FPL player news')
        if d:
            d['action']='ruled_out' if p.get('status') in ('i','s','u') else ('doubt' if p.get('status')=='d' else 'monitor')
            d['summary']=f"Official FPL flags {p['web_name']} as "+({'i':'injured','s':'suspended','u':'unavailable','d':'doubtful'}.get(p.get('status'),'having a news update'))+'. Check the source note and GW scope.'
            d['import_warnings'].append('FPL status is current; confirm which gameweek(s) the note affects.')
            drafts.append(d)
    return drafts


async def import_sources(bootstrap,fetch=None,now=None):
    now=now or datetime.now(timezone.utc)
    gw=next((e['id'] for e in bootstrap.get('events',[]) if e.get('is_next')),None)
    if gw is None:return {'items':[],'sources':[],'message':'No upcoming gameweek is available.'}
    players=bootstrap.get('elements',[])
    teams={t['id']:t.get('short_name','') for t in bootstrap.get('teams',[])}
    async def get(url):return await fetch(url) if fetch else await asyncio.to_thread(download,url)
    sources=[next(s for s in SOURCES if s['id']==sid) for sid in IMPORT_IDS]
    fetched=await asyncio.gather(*(get(s['url']) for s in sources),return_exceptions=True)
    items=[];statuses=[]
    for source,html in zip(sources,fetched):
        if isinstance(html,Exception):
            statuses.append({'source':source['label'],'status':'unavailable','message':'Could not retrieve this source. Existing approvals are unchanged.'});continue
        try:
            drafts,article=parse_page(html,source,players,gw,now,teams)
            if source['id']=='fpl_podcast' and not publication(article) and article.article_id and article.article_id.isdigit():
                linked='https://www.premierleague.com/en/news/'+article.article_id
                # Only follow the numeric article ID embedded in the fixed official page.
                try:
                    extra=Article();extra.feed(await get(linked));published=publication(extra)
                    if published:
                        for d in drafts:
                            d['published_at']=published.isoformat();d['expires_at']=(published+timedelta(days=14)).isoformat();d['url']=linked;d['title']=(extra.title or d['title'])[:180]
                            d['id']='import-'+hashlib.sha256((d['import_key']+'|'+published.isoformat()).encode()).hexdigest()[:24]
                            d['import_key']=d['id'][7:]
                            d['import_warnings']=[w for w in d['import_warnings'] if not w.startswith('Publication date unavailable')]
                            if now-published>timedelta(days=14):d['import_warnings'].append('Source is older than 14 days; obtain a fresh report.')
                except Exception:pass
            items.extend(drafts)
            statuses.append({'source':source['label'],'status':'drafts' if drafts else 'no_extractable_items','count':len(drafts),'message':('Drafts require source review.' if drafts else 'No player updates could be extracted. This is not confirmation that all players are fit.')})
        except Exception:
            statuses.append({'source':source['label'],'status':'parse_error','message':'Source layout could not be read. Review the original page manually.'})
    api_items=fpl_news(bootstrap,gw,now);items.extend(api_items)
    statuses.append({'source':'Official FPL player news','status':'drafts' if api_items else 'no_recent_items','count':len(api_items),'message':'Recent dated FPL news notes supplement the injury page. No missing note is treated as fitness confirmation.'})
    unique={d['id']:d for d in items}
    items=list(unique.values());items.sort(key=lambda d:(d['action']!='ruled_out',d['action']!='doubt',d['source_id']))
    return {'items':items[:100],'sources':statuses,'fetched_at':now.isoformat(),'truncated':len(items)>100,
            'message':'Automatic drafts only. Review player, date, gameweek, interpretation and source before approval. Podcast imports cover written summaries, not audio transcripts.'}


async def cached_import(bootstrap):
    # Global cache and lock: simultaneous public requests cannot fan out source fetches.
    key=(next((e['id'] for e in bootstrap.get('events',[]) if e.get('is_next')),None),tuple((p['id'],identity(p)) for p in bootstrap.get('elements',[])))
    async with _LOCK:
        if _CACHE.get('key')==key and time.monotonic()-_CACHE.get('at',0)<TTL:
            result=copy.deepcopy(_CACHE['result']);result['cached']=True;return result
        result=await import_sources(bootstrap)
        _CACHE.update(key=key,at=time.monotonic(),result=copy.deepcopy(result))
        result['cached']=False;return result
