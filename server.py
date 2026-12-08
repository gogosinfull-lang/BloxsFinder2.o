import json, os, re, urllib.request, urllib.parse, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from time import monotonic
ROOT=Path(__file__).resolve().parent
USERS='https://users.roblox.com/v1'
THUMBS='https://thumbnails.roblox.com/v1/users/'
@lru_cache(maxsize=256)
def request_json(url,payload=None,bucket=0):
    req=urllib.request.Request(url,data=payload,headers={'User-Agent':'BloxFinder/1.0','Accept':'application/json','Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=10) as res:
        return json.load(res)
def api(url,data=None):
    return request_json(url,json.dumps(data).encode() if data is not None else None,int(monotonic()//90))
def query_url(base,**params):
    return base+'?'+urllib.parse.urlencode(params)
def thumbnails(ids,kind,size):
    if not ids: return {}
    try:
        data=api(query_url(THUMBS+kind,userIds=','.join(map(str,ids)),size=size,format='Png',isCircular='false'))
        result={}
        for item in data.get('data',[]):
            url=item.get('imageUrl') or ''
            host=urllib.parse.urlsplit(url).hostname or ''
            if item.get('state')=='Completed' and url.startswith('https://') and (host=='rbxcdn.com' or host.endswith('.rbxcdn.com')):
                result[item['targetId']]=url
        return result
    except Exception: return {}
def search(q):
    matches=[]
    if q.isascii() and q.isdigit():
        try: matches=[api(USERS+'/users/'+str(int(q)))]
        except urllib.error.HTTPError as e:
            if e.code!=404: raise
    else:
        if re.fullmatch(r'[A-Za-z0-9_]{1,20}',q):
            try: matches=api(USERS+'/usernames/users',{'usernames':[q],'excludeBannedUsers':False}).get('data',[])
            except Exception: pass
        if not matches: matches=api(query_url(USERS+'/users/search',keyword=q,limit=25)).get('data',[])
    clean=[]; seen=set()
    for u in matches:
        if not isinstance(u.get('id'),int) or u['id'] in seen: continue
        seen.add(u['id'])
        clean.append({'id':u['id'],'name':u.get('name','Unknown'),'displayName':u.get('displayName') or u.get('name','Unknown'),'verified':bool(u.get('hasVerifiedBadge'))})
    ids=[u['id'] for u in clean]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(thumbnails,ids,'avatar','420x420')
        h=pool.submit(thumbnails,ids,'avatar-headshot','150x150')
        avatars,heads=a.result(),h.result()
    for u in clean: u.update(avatar=avatars.get(u['id']),headshot=heads.get(u['id']))
    return clean

def image_map(url,params):
    try:
        out={}
        for row in api(query_url(url,**params)).get('data',[]):
            link=row.get('imageUrl') or ''
            host=urllib.parse.urlsplit(link).hostname or ''
            if row.get('state')=='Completed' and link.startswith('https://') and (host=='rbxcdn.com' or host.endswith('.rbxcdn.com')):
                out[row.get('targetId')]=link
        return out
    except Exception: return {}
def games_lookup(q,cursor='',session='00000000-0000-4000-8000-000000000001'):
    ids=[]
    next_cursor=None
    m=re.fullmatch(r'https?://(?:www\.)?roblox\.com/games/(\d+)(?:/[^?#]*)?(?:[?#].*)?',q,re.I)
    if m or re.fullmatch(r'\d{1,18}',q):
        place=m.group(1) if m else q
        u=api('https://apis.roblox.com/universes/v1/places/'+place+'/universe')
        if u.get('universeId'): ids.append(u['universeId'])
    elif re.fullmatch(r'universe:\d{1,18}',q,re.I):
        ids=[int(q.split(':')[1])]
    else:
        # Use Roblox's public keyword search rather than a fixed game list.
        params=dict(searchQuery=q,sessionId=session,pageType='all')
        if cursor: params['pageToken']=cursor
        response=api(query_url('https://apis.roblox.com/search-api/omni-search',**params))
        next_cursor=response.get('nextPageToken')
        def walk(x):
            if isinstance(x,dict):
                uid=x.get('universeId')
                if isinstance(uid,int) and uid>0 and uid not in ids: ids.append(uid)
                if str(x.get('contentType','')).lower() in ('game','experience'):
                    cid=x.get('contentId')
                    if isinstance(cid,int) and cid>0 and cid not in ids: ids.append(cid)
                for v in x.values(): walk(v)
            elif isinstance(x,list):
                for v in x: walk(v)
        walk(response)
    ids=ids[:100]
    if not ids: return {'games':[],'nextCursor':next_cursor}
    data=api(query_url('https://games.roblox.com/v1/games',universeIds=','.join(map(str,ids)))).get('data',[])
    icons=image_map('https://thumbnails.roblox.com/v1/games/icons',dict(universeIds=','.join(map(str,ids)),size='150x150',format='Png',isCircular='false'))
    return {'games':[dict(id=g.get('id'),placeId=g.get('rootPlaceId'),name=g.get('name'),creator=(g.get('creator') or {}).get('name'),playing=g.get('playing'),visits=g.get('visits'),created=g.get('created'),updated=g.get('updated'),favorites=g.get('favoritedCount'),maxPlayers=g.get('maxPlayers'),image=icons.get(g.get('id'))) for g in data if g.get('rootPlaceId')],'nextCursor':next_cursor}
def marketplace_lookup(q,cursor,category,sort,price_filter='paid'):
    # Read-only public avatar catalog; all purchases stay on the official platform.
    p={'Category':category,'Keyword':q,'Limit':30,'SortType':sort,'SortAggregation':5}
    p['IncludeNotForSale']='false'
    if price_filter=='paid': p['MinPrice']=1
    if price_filter=='free': p['MaxPrice']=0
    if cursor: p['Cursor']=cursor
    response=api(query_url('https://catalog.roblox.com/v1/search/items/details',**p))
    data=response.get('data',[])
    assets=[str(x['id']) for x in data if x.get('itemType')=='Asset' and isinstance(x.get('id'),int)]
    bundles=[str(x['id']) for x in data if x.get('itemType')=='Bundle' and isinstance(x.get('id'),int)]
    params=dict(size='150x150',format='Png',isCircular='false')
    ai=image_map('https://thumbnails.roblox.com/v1/assets',dict(params,assetIds=','.join(assets))) if assets else {}
    bi=image_map('https://thumbnails.roblox.com/v1/bundles/thumbnails',dict(params,bundleIds=','.join(bundles))) if bundles else {}
    items=[]
    for x in data:
        if not isinstance(x.get('id'),int) or x.get('itemType') not in ('Asset','Bundle'): continue
        status=str(x.get('priceStatus') or '').lower()
        price=x.get('price')
        if status in ('offsale','noresellers'): kind='unavailable'
        elif status=='free': kind='free'; price=0
        elif isinstance(price,(int,float)) and price>0: kind='paid'
        elif isinstance(x.get('lowestPrice'),(int,float)) and x['lowestPrice']>0: kind='paid'; price=x['lowestPrice']
        elif price==0: kind='free'
        else: kind='unknown'
        if price_filter in ('paid','free') and kind!=price_filter: continue
        items.append(dict(priceKind=kind,id=x['id'],type=x['itemType'],name=x.get('name'),creator=x.get('creatorName'),price=price,priceStatus=x.get('priceStatus'),image=(ai if x['itemType']=='Asset' else bi).get(x['id'])))
    return {'items':items,'nextCursor':response.get('nextPageCursor')}

class Handler(BaseHTTPRequestHandler):
    def send(self,status,body,content_type='application/json; charset=utf-8'):
        if isinstance(body,dict): body=json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' https://*.rbxcdn.com; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        path=urllib.parse.urlsplit(self.path)
        if path.path=='/' and not urllib.parse.parse_qs(path.query).get('q'): return self.send(200,(ROOT/'landing.html').read_bytes(),'text/html; charset=utf-8')
        if path.path in ('/','/players'): return self.send(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        if path.path=='/tools': return self.send(200,(ROOT/'tools.html').read_bytes(),'text/html; charset=utf-8')
        if path.path=='/robots.txt': return self.send(200,b'User-agent: *\nDisallow: /api/\nSitemap: https://bloxs-finder.onrender.com/sitemap.xml\n','text/plain; charset=utf-8')
        if path.path=='/sitemap.xml':
            urls=['/','/players','/tools','/explore?tab=games','/explore?tab=market']
            xml='<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+''.join('<url><loc>https://bloxs-finder.onrender.com'+u+'</loc></url>' for u in urls)+'</urlset>'
            return self.send(200,xml.encode(),'application/xml; charset=utf-8')
        if path.path=='/explore': return self.send(200,(ROOT/'explore.html').read_bytes(),'text/html; charset=utf-8')
        if path.path in ('/api/games','/api/marketplace'):
            params=urllib.parse.parse_qs(path.query)
            q=params.get('q',[''])[0].strip()
            cursor=params.get('cursor',[''])[0]
            category=params.get('category',['1'])[0]
            sort=params.get('sort',['0'])[0]
            price_filter=params.get('priceFilter',['paid'])[0]
            session=params.get('session',['00000000-0000-4000-8000-000000000001'])[0]
            if not re.fullmatch(r'[a-fA-F0-9-]{36}',session): session='00000000-0000-4000-8000-000000000001'
            if len(q)>180 or len(cursor)>1500 or category not in ('0','1','2','3','4','5','11','13','12') or sort not in ('0','1','2','3','4','5') or price_filter not in ('paid','free','all'): return self.send(400,{'error':'Invalid search.'})
            try:
                if path.path=='/api/games':
                    return self.send(200,games_lookup(q or 'obby',cursor,session))
                return self.send(200,marketplace_lookup(q,cursor,category,sort,price_filter))
            except Exception:
                return self.send(503,{'error':'Roblox search is temporarily unavailable. Try again shortly or use a game link.'})
        if path.path=='/health': return self.send(200,{'status':'ok'})
        if path.path=='/api/details':
            uid=urllib.parse.parse_qs(path.query).get('id',[''])[0]
            if not re.fullmatch(r'[0-9]{1,18}',uid): return self.send(400,{'error':'Invalid user ID.'})
            try:
                u=api(USERS+'/users/'+uid)
                return self.send(200,{'created':u.get('created'),'verified':bool(u.get('hasVerifiedBadge'))})
            except Exception: return self.send(503,{'error':'Profile details unavailable. Try again later.'})
        if path.path=='/api/search':
            q=urllib.parse.parse_qs(path.query).get('q',[''])[0].strip()
            m=re.fullmatch(r'https?://(?:www\.)?roblox\.com/users/(\d+)(?:/[^?#]*)?(?:[?#].*)?',q,re.I)
            if m: q=m.group(1)
            if not q or len(q)>50: return self.send(400,{'error':'Enter a username, display name or user ID.'})
            try: return self.send(200,{'players':search(q)})
            except urllib.error.HTTPError as e:
                return self.send(503,{'error':'Roblox is limiting requests. Try again later.' if e.code==429 else 'Roblox returned an error. Try again later.'})
            except Exception: return self.send(503,{'error':'Could not connect to Roblox. Try again later.'})
        self.send(404,{'error':'Not found'})
    def log_message(self,*args): pass
if __name__=='__main__':
    port=int(os.environ.get('PORT','8765'))
    print('BloxFinder running on port '+str(port),flush=True)
    ThreadingHTTPServer(('0.0.0.0' if os.environ.get('PORT') else '127.0.0.1',port),Handler).serve_forever()
