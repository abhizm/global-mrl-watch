"""Read-only health checks and durable review notifications; no legal approvals."""
import os,json,hashlib,subprocess,sys
from pathlib import Path
from datetime import datetime,timezone
from urllib.parse import urlsplit
import requests
VERSION='2.1.1'
def now(): return datetime.now(timezone.utc).isoformat()
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def save(p,v):
    p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix('.tmp'); t.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8'); t.replace(p)
def digest(v): return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def recent(s):
    try: return 0 <= (datetime.now(timezone.utc)-datetime.fromisoformat(s)).total_seconds() < 21600
    except (ValueError,TypeError): return False

def collect(root):
    out=root/'docs/data'; problems={}; events=[]
    def get(name):
        try: return read(out/name)
        except (OSError,ValueError): problems[name]='Missing or unreadable status'; return None
    main=get('status.json')
    if isinstance(main,list):
        for r in main:
            name=r['source']; state=r['status']
            if name=='Microsoft Teams' or name in ('FSSAI numeric comparison','Codex numeric comparison'): continue
            if not recent(r.get('date')) or 'failed' in state.lower(): problems[name]='Failed or stale observation'
        if not any(r.get('source')=='EU numeric comparison' for r in main): problems['EU']='Missing numerical status'
    f=get('fssai_compendium_status.json')
    if f:
        if not f.get('freshness_confirmed'): problems['FSSAI freshness']='Latest edition not established; reference only'
        if f.get('download_method') not in ('official HTTP','official browser request'): problems['FSSAI retrieval']='Online retrieval unavailable'
        if str(f.get('status','')).startswith('Failed'): problems['FSSAI extraction']='Extraction failed'
        if len(f.get('discovered_urls',[]))>1: problems['FSSAI edition review']='Additional compendium links require review'
    problems['FSSAI coverage']='Notification pagination not verified'
    c=get('codex_numeric_status.json')
    if c and (not recent(c.get('checked_at')) or c.get('status') not in ('Reference established','Compared; review required')): problems['Codex']='Failed or stale observation'
    for name in ('fssai_change_status.json','codex_verification_status.json'):
        s=get(name)
        if s and not s.get('protected_keys'): problems[name]='Protected baseline not released'
    h=get('history.json')
    if isinstance(h,list):
        for r in h:
            if recent(r.get('date')) and r.get('authority')=='EU' and r.get('pesticide'):
                events.append(('EU observation',r))
    p=root/'snapshots/codex_numeric/change_history.json'
    if p.exists():
        for r in read(p).values():
            if recent(r.get('first_seen')): events.append(('Codex observation',r))
    return problems,events

def prepare(root):
    p=root/'snapshots/stability/outbox.json'; ledger=read(p) if p.exists() else {'messages':{},'problems':{}}
    problems,events=collect(root)
    def add(kind,body,key):
        ledger['messages'].setdefault(digest(key),{'kind':kind,'body':body,'state':'pending','created_at':now()})
    for k,v in problems.items():
        if ledger['problems'].get(k)!=v: add('Monitoring issue',{'source':k,'status':v},['issue',k,v,now()])
    for k in ledger['problems'].keys()-problems.keys(): add('Monitoring recovery',{'source':k,'status':'Issue no longer reported; check source status'},['recovery',k,now()])
    for kind,r in events: add(kind,r,[kind,r])
    ledger['problems']=problems; save(p,ledger)
    sizes={str(x.relative_to(root)):x.stat().st_size for x in (root/'docs').rglob('*') if x.is_file()}
    status={'version':VERSION,'checked_at':now(),'issues':problems,'docs_bytes':sum(sizes.values()),'large_files':[k for k,v in sizes.items() if v>=95*1024*1024],'pending':sum(m['state']=='pending' for m in ledger['messages'].values()),'status':'Observations only; no legal approval'}
    save(root/'docs/data/stability_status.json',status); return status

def persist(root):
    # Persist the claim remotely BEFORE making an external side effect.
    for args in (['git','add','snapshots/stability/outbox.json'],['git','commit','-m','Persist monitoring notification state'],['git','push']): subprocess.run(args,cwd=root,check=True)

def payload(m):
    body=m['body']; lines=[]
    for k in ('authority','pesticide','commodity','old','new','unit','effective_date','reference','source','classification','key','status','impact'):
        if body.get(k): lines.append(f'{k}: {body[k]}')
    for k in ('previous','revised'):
        if k in body:
            lines.append(k+': '+json.dumps(body[k],ensure_ascii=False)[:3500])
    return {'type':'message','attachments':[{'contentType':'application/vnd.microsoft.card.adaptive','content':{'type':'AdaptiveCard','version':'1.2','body':[{'type':'TextBlock','text':m['kind']+' — REVIEW REQUIRED','weight':'Bolder','wrap':True},{'type':'TextBlock','text':'\n'.join(lines)[:9000],'wrap':True},{'type':'TextBlock','text':'Not a verified legal change. Review official evidence before updating LIMS.','wrap':True}],'actions':[{'type':'Action.OpenUrl','title':'Review dashboard','url':'https://abhizm.github.io/global-mrl-watch/'}]}}]}

def deliver(root,commit=persist,post=requests.post):
    p=root/'snapshots/stability/outbox.json'; ledger=read(p); url=os.getenv('TEAMS_WEBHOOK_URL',''); u=urlsplit(url)
    if u.scheme!='https' or not u.hostname or u.username or u.password: raise ValueError('Webhook missing or invalid')
    for m in ledger['messages'].values():
        if m['state']!='pending': continue
        m['state']='uncertain'; save(p,ledger); commit(root)
        try:
            r=post(url,json=payload(m),timeout=30,allow_redirects=False)
            m['state']='accepted' if 200<=r.status_code<300 else 'pending' if r.status_code==429 else 'uncertain' if r.status_code>=500 else 'rejected'
        except requests.RequestException: m['state']='uncertain'
        if m['state']!='uncertain': save(p,ledger); commit(root)
    return {s:sum(m['state']==s for m in ledger['messages'].values()) for s in ('pending','accepted','uncertain','rejected')}
if __name__=='__main__': print(json.dumps((deliver if sys.argv[1:]==['deliver'] else prepare)(Path('.')),indent=2))
