import os,json,hashlib,datetime,pathlib,csv
import requests
from bs4 import BeautifulSoup
from openpyxl import Workbook
P=pathlib.Path('docs/data'); P.mkdir(parents=True,exist_ok=True)
S=pathlib.Path('snapshots'); S.mkdir(exist_ok=True)
SOURCES={'FSSAI regulations':'https://www.fssai.gov.in/cms/food-safety-and-standards-regulations.php','FSSAI database':'https://sites.fssai.gov.in/dataportal/advanced_search.php','EU legislation':'https://food.ec.europa.eu/plants/pesticides/maximum-residue-levels/eu-legislation-mrls_en','Codex':'https://codex.fao.org/codex-texts/codex-online-databases/pesticides-residues'}
def load(p,default): return json.loads(p.read_text()) if p.exists() else default
def save(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
def fetch(url):
 r=requests.get(url,timeout=90,headers={'User-Agent':'GlobalMRLWatch/1.0 regulatory monitoring'}); r.raise_for_status(); return r

def compare(old,new):
 return [(k,old.get(k),new.get(k)) for k in sorted(old.keys()|new.keys()) if old.get(k)!=new.get(k)]
def teams_payload(alerts):
 return {'type':'message','attachments':[{'contentType':'application/vnd.microsoft.card.adaptive','contentUrl':None,'content':{'$schema':'http://adaptivecards.io/schemas/adaptive-card.json','type':'AdaptiveCard','version':'1.2','body':[{'type':'TextBlock','text':'Global MRL Watch | Monitoring alert','weight':'Bolder','size':'Medium','wrap':True},{'type':'TextBlock','text':f'{len(alerts)} monitoring events. Changes are candidates, not verified legal revisions.','wrap':True},{'type':'TextBlock','text':'\n'.join('- '+str(a)[:500] for a in alerts[:20]),'wrap':True},{'type':'TextBlock','text':'Review the dashboard and official evidence before changing LIMS.','wrap':True}]}}]}

def send_teams(webhook,alerts):
 if not webhook.startswith('https://'): return False
 try:
  response=requests.post(webhook,json=teams_payload(alerts),timeout=30,allow_redirects=False)
  return 200 <= response.status_code < 300
 except requests.RequestException: return False

def main():
 now=datetime.datetime.now(datetime.timezone.utc).isoformat(); history=load(P/'history.json',[]); status=[]; alerts=[]
 for name,url in SOURCES.items():
  try:
   r=fetch(url); soup=BeautifulSoup(r.content,'html.parser'); main=soup.find('main') or soup.find('body');
   if not main: raise ValueError('No page body')
   for t in main.select('script,style,nav,footer,header'): t.decompose()
   body=' '.join(main.stripped_strings); links=sorted(set((a.get_text(' ',strip=True),requests.compat.urljoin(r.url,a['href'])) for a in main.select('a[href]') if a.get_text(strip=True)))
   if len(body)<300: raise ValueError('Unexpected short page')
   current={'text':body,'links':links}; p=S/(name.replace(' ','_')+'.json'); old=load(p,None)
   if old is not None and old!=current:
    added=[x for x in links if x not in [tuple(y) for y in old['links']]]; removed=[x for x in old['links'] if tuple(x) not in links]
    event={'date':now,'authority':name,'type':'Source page changed','pesticide':'','commodity':'','old':'','new':'','unit':'','effective_date':'','reference':'','source':url,'review':'Awaiting verification','details':json.dumps({'added_links':added,'removed_links':removed},ensure_ascii=False),'impact':'Review official evidence before LIMS changes'}; history.append(event); alerts.append(name+' page changed')
   save(p,current); status.append({'source':name,'status':'Baseline created' if old is None else 'Checked','date':now})
  except Exception as e: status.append({'source':name,'status':'FAILED: '+str(e),'date':now}); alerts.append(name+' failed')
 # Optional normalized official exports: one CSV per authority, supplied by URL or repository file.
 for authority in ['EU','FSSAI','Codex']:
  try:
   url=os.getenv(authority.upper()+'_CSV_URL',''); local=pathlib.Path('inputs')/(authority+'.csv')
   if not url and not local.exists(): status.append({'source':authority+' numeric comparison','status':'Not configured','date':now}); continue
   import io
   data=fetch(url).content.decode('utf-8-sig') if url else local.read_text(encoding='utf-8-sig'); rows=list(csv.DictReader(io.StringIO(data))); current={}
   for row in rows:
    key=json.dumps([row['pesticide'],row['commodity'],row.get('residue_definition',''),row.get('qualifier','')],ensure_ascii=False); value={k:row.get(k,'') for k in ['mrl','unit','effective_date','reference','source']}
    if not row['pesticide'] or not row['commodity'] or not value['mrl'] or not value['unit'] or not value['source'] or key in current: raise ValueError('Missing field or duplicate key')
    current[key]=value
   p=S/(authority+'_numeric.json'); old=load(p,None)
   if not current or (old and len(current)<.8*len(old)): raise ValueError('Empty or unexpectedly reduced dataset')
   if old is not None:
    for key,a,b in compare(old,current):
     pesticide,commodity,residue,qualifier=json.loads(key); v=b or a
     event={'date':now,'authority':authority,'type':'Added record' if a is None else 'Missing record' if b is None else 'Record revised','pesticide':pesticide,'commodity':commodity,'old':a['mrl'] if a else '', 'new':b['mrl'] if b else '', 'unit':v['unit'],'effective_date':v['effective_date'],'reference':v['reference'],'source':v['source'],'review':'Awaiting verification','details':json.dumps({'previous':a,'current':b,'residue_definition':residue,'qualifier':qualifier},ensure_ascii=False),'impact':'Review LOQ and LIMS specification'}; history.append(event); alerts.append(authority+' '+pesticide+' / '+commodity)
   save(p,current); status.append({'source':authority+' numeric comparison','status':f'{len(current)} records checked','date':now})
  except Exception as e: status.append({'source':authority+' numeric comparison','status':'FAILED: '+str(e),'date':now}); alerts.append(authority+' numeric comparison failed')
 save(P/'history.json',history); save(P/'status.json',status)
 fields=['date','authority','type','pesticide','commodity','old','new','unit','effective_date','reference','source','review','details','impact']
 def safe(x): return "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@')) else x
 with (P/'history.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows({k:safe(v) for k,v in x.items()} for x in history)
 wb=Workbook(); ws=wb.active; ws.title='MRL changes'; ws.append(fields)
 for x in history: ws.append([safe(x.get(k,''))[:32767] for k in fields])
 ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions; wb.save(P/'history.xlsx')
 webhook=os.getenv('TEAMS_WEBHOOK_URL','')
 test=os.getenv('TEAMS_TEST','false').lower()=='true'
 if test: alerts.insert(0,'Test notification: Teams connection check (not a regulatory change).')
 if alerts and webhook:
  if not send_teams(webhook,alerts): print('::warning::Teams delivery failed; check workflow run history and configuration.')
 elif test: print('::warning::TEAMS_WEBHOOK_URL is not configured.')
if __name__=='__main__': main()
