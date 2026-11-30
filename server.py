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
        if path.path=='/': return self.send(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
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
