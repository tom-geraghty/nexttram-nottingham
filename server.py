"""NextTram personal-test prototype. Python 3.10+, beautifulsoup4, tzdata."""
import csv, io, json, os, re, threading, time, zipfile
from pathlib import Path
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parent
UK=ZoneInfo('Europe/London')
NAPTAN='https://naptan.api.dft.gov.uk/v1/access-nodes?atcoAreaCodes=940&dataFormat=csv'
BUS='https://bustimes.org/stops/'
# NET's Christmas 2026 arrangements (support.thetram.net seasonal timetable article).
# The upstream timetable data has no trams on Boxing Day and mixes Sunday and weekday
# times on 28 Dec, so these dates are served from a Sunday in the same seasonal timetable.
# None = no trams. Update this table each year.
SPECIAL_DAYS={'2026-12-25':None,'2026-12-26':'2026-12-27','2026-12-28':'2026-12-27','2027-01-01':'2027-01-03'}
LOCK=threading.Lock(); CACHE={}; LAST=0

def get(url):
    req=Request(url,headers={'User-Agent':'NextTram Nottingham personal prototype/0.1','Accept':'text/html,text/csv,application/zip,*/*'})
    with urlopen(req,timeout=25) as r: return r.read()

COMPASS={'N':'North','S':'South','E':'East','W':'West','NE':'North-east','NW':'North-west','SE':'South-east','SW':'South-west'}

def platform_label(code,indicator,bearing):
    """Readable fallback label; the page replaces it with 'Towards ...' once departures load."""
    m=re.search(r'\b(N|S|E|W|NE|NW|SE|SW)\s*-\s*bound\b',indicator,re.I)
    d=(m.group(1) if m else bearing.strip()).upper()
    if d in COMPASS:return COMPASS[d]+' bound'
    m=re.search(r'(\d+)$',code)
    return f'Platform {m.group(1)}' if m else 'Platform'

def parse_stops(raw):
    if raw.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw=z.read(next(n for n in z.namelist() if n.lower().endswith('stops.csv')))
    groups={}
    for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        code=r.get('ATCOCode','').strip()
        if not re.fullmatch(r'9400ZZNO[A-Z0-9]+',code) or r.get('Status','').lower() in ('del','inactive'): continue
        if r.get('StopType') and r['StopType']!='PLT': continue
        try: lat,lon=float(r['Latitude']),float(r['Longitude'])
        except (KeyError,ValueError,TypeError): continue
        name=re.sub(r'\s+Tram Stop$','',r.get('CommonName',''),flags=re.I).strip()
        if not name: continue
        g=groups.setdefault(name,{'name':name,'lat':0.,'lon':0.,'platforms':[]})
        g['lat']+=lat;g['lon']+=lon;g['platforms'].append({'id':code,'label':platform_label(code,r.get('Indicator',''),r.get('Bearing',''))})
    for g in groups.values():
        n=len(g['platforms']);g['lat']/=n;g['lon']/=n
    if len(groups)<35: raise ValueError(f'Only {len(groups)} NET stops identified; check NaPTAN CSV format and coverage')
    return sorted(groups.values(),key=lambda g:g['name'])

def stops():
    with LOCK:
        if 'stops' in CACHE:return CACHE['stops']
        f=ROOT/'stops.csv'
        raw=f.read_bytes() if f.exists() else get(NAPTAN)
        result=parse_stops(raw);CACHE['stops']=result;return result

def parse_departures(html, now):
    soup=BeautifulSoup(html,'html.parser'); found=False; out=[]
    for table in soup.find_all('table'):
        headers=[c.get_text(' ',strip=True).lower() for c in table.select('thead th')]
        if not headers:
            first=table.find('tr');headers=[c.get_text(' ',strip=True).lower() for c in first.find_all(['th','td'],recursive=False)] if first else []
        if 'scheduled' not in headers or 'to' not in headers:continue
        found=True; si=headers.index('scheduled');di=headers.index('to')
        prev=None; day=now.date()
        for row in table.find_all('tr'):
            cells=row.find_all(['td','th'],recursive=False)
            if len(cells)<=max(si,di) or cells[0].get_text(' ',strip=True).upper()!='TRAM':continue
            text=cells[si].get_text(' ',strip=True);m=re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b',text)
            if not m:continue
            h,minute=map(int,m.groups());t=h*60+minute
            if prev is not None and t<prev-720:day+=timedelta(days=1)
            elif prev is None and t<now.hour*60+now.minute-720:day+=timedelta(days=1)
            prev=t;dt=datetime.combine(day,datetime.min.time(),UK).replace(hour=h,minute=minute)
            if dt>=now-timedelta(minutes=1):out.append({'destination':cells[di].get_text(' ',strip=True),'at':dt.isoformat()})
    if not found:raise ValueError('Upstream scheduled departures table not found')
    return sorted(out,key=lambda x:x['at'])

def departures(code,now=None):
    global LAST
    with LOCK:
        now=now or datetime.now(UK); cached=CACHE.get(code)
        if cached and time.monotonic()-cached[0]<90:return cached[1]
        day=now.date().isoformat(); notice=None; shift=timedelta(0); when=now
        if day in SPECIAL_DAYS:
            sub=SPECIAL_DAYS[day]
            if sub is None:
                result={'departures':[],'notice':'No trams run on Christmas Day.','source':'NET published arrangements','fetched_at':now.isoformat()}
                CACHE[code]=(time.monotonic(),result);return result
            when=datetime.combine(date.fromisoformat(sub),now.timetz()); shift=now.date()-when.date()
            notice='Bank holiday: NET runs a Sunday service today.'
        time.sleep(max(0,2-(time.monotonic()-LAST)))
        query=urlencode({'date':when.date().isoformat(),'time':when.strftime('%H:%M')})
        try:raw=get(BUS+code+'?'+query)
        finally:LAST=time.monotonic()
        deps=[{**x,'at':(datetime.fromisoformat(x['at'])+shift).isoformat()} for x in parse_departures(raw,when)]
        result={'departures':deps,'source':'bustimes.org scheduled column','fetched_at':now.isoformat()}
        if notice:result['notice']=notice
        CACHE[code]=(time.monotonic(),result);return result
class Handler(BaseHTTPRequestHandler):
    def send_json(self,status,obj):
        raw=json.dumps(obj).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        path=urlsplit(self.path).path
        try:
            if path=='/healthz':self.send_json(200,{'status':'ok'})
            elif path=='/':
                raw=(ROOT/'index.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(raw)
            elif path=='/api/stops':self.send_json(200,{'stops':stops()})
            elif path.startswith('/api/departures/'):
                code=path.rsplit('/',1)[1]
                if not re.fullmatch(r'9400ZZNO[A-Z0-9]+',code):self.send_json(400,{'error':'Invalid NET platform ID'});return
                if code not in {p['id'] for stop in stops() for p in stop['platforms']}:self.send_json(404,{'error':'Unknown NET platform'});return
                self.send_json(200,departures(code))
            else:self.send_json(404,{'error':'Not found'})
        except Exception as e:self.send_json(502,{'error':str(e)[:200]})
if __name__=='__main__':
    port=int(os.environ.get('PORT','8765'))
    host=os.environ.get('HOST','0.0.0.0' if 'PORT' in os.environ else '127.0.0.1')
    print(f'NextTram listening on {host}:{port}',flush=True)
    ThreadingHTTPServer((host,port),Handler).serve_forever()
