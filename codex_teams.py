"""V1.3.3 Teams delivery; run after codex_numeric.py in the same workflow."""
import os, json, time
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit
import requests
from codex_numeric import digest, save, signature
VERSION='1.3.3'

def load(p): return json.loads(p.read_text(encoding='utf-8'))
def now(): return datetime.now(timezone.utc).isoformat()
def official(u):
    p=urlsplit(u)
    return p.scheme=='https' and p.hostname in ('codex.fao.org','www.fao.org','fao.org') and not p.username and not p.password and bool(p.path.strip('/'))
def check(item, observed, releases):
    a,b=item['previous'],item['revised']; k=item['key']; d=item['attestation']
    evidence=digest(['change',k,a,b]); rid=digest(['change',k,evidence])
    if not (item['kind']=='change' and item['approval_status']=='Approved' and item['alert_eligible'] is True and d['decision']=='Approve' and d['review_id']==rid==item['review_id'] and d['evidence_sha256']==evidence==item['evidence_sha256'] and official(d['official_reference']) and d['reviewer_id'].strip() and d['review_note'].strip()): raise ValueError('Invalid approval evidence')
    if not a or not b or observed.get(k)!=b or not any(r.get(k)==a for r in releases): raise ValueError('Missing protected or observed evidence')
    if len({signature(r) for r in a})!=1 or len({signature(r) for r in b})!=1 or signature(a[0])[1:]!=signature(b[0])[1:]: raise ValueError('Ambiguous or changed scope')
    x,y=Decimal(a[0]['mrl']),Decimal(b[0]['mrl'])
    if not x.is_finite() or not y.is_finite() or min(x,y)<0 or x==y or item['classification']!=('Stricter' if y<x else 'Relaxed'): raise ValueError('Invalid numerical change')
    return rid

def card(item=None):
    test=item is None
    if test:
        a={'pesticide':'Example pesticide','commodity':'Rice','mrl':'0.50','unit':'mg/kg'}; b=dict(a,mrl='0.10'); kind='Stricter'; ref='https://codex.fao.org/'; impact='Demonstration only; no laboratory action required.'; rid='TEST'
    else:
        a,b=item['previous'][0],item['revised'][0]; kind=item['classification']; ref=item['attestation']['official_reference']; impact=item['impact']; rid=item['review_id']
    x,y=Decimal(a['mrl']),Decimal(b['mrl']); pct=f'{(y-x)/x*100:+.2f}%' if x else 'Not applicable (previous limit zero)'
    facts=[('Pesticide',b['pesticide']),('Commodity',b['commodity']),('Previous MRL',f'{x:f} {a["unit"]}'),('Revised MRL',f'{y:f} {b["unit"]}'),('Change',kind+' / '+pct),('Adoption year',b.get('year') or 'Not supplied'),('Symbols',b.get('symbols') or 'None'),('Review ID',rid)]
    body=[{'type':'TextBlock','text':'TEST ONLY — NOT A REGULATORY CHANGE' if test else 'Codex — Human-approved numerical change','weight':'Bolder','size':'Medium','wrap':True},{'type':'FactSet','facts':[{'title':k,'value':v} for k,v in facts]},{'type':'TextBlock','text':impact,'wrap':True},{'type':'TextBlock','text':'Human attestation; confirm applicability before changing specifications.' if not test else 'Webhook connectivity test only.','wrap':True}]
    return {'type':'message','attachments':[{'contentType':'application/vnd.microsoft.card.adaptive','contentUrl':None,'content':{'$schema':'http://adaptivecards.io/schemas/adaptive-card.json','type':'AdaptiveCard','version':'1.2','body':body,'actions':[{'type':'Action.OpenUrl','title':'Official Codex reference','url':ref}]}}]}

def post(url,payload):
    # Retry explicit throttling only. A timeout or 5xx may have accepted the message.
    for attempt in range(3):
        try: r=requests.post(url,json=payload,timeout=(10,30),allow_redirects=False)
        except requests.RequestException: return 'uncertain'
        if 200<=r.status_code<300: return 'accepted'
        if r.status_code==429:
            if attempt==2: return 'retryable'
            try: delay=min(60,max(1,int(r.headers.get('Retry-After','5'))))
            except ValueError: delay=5
            time.sleep(delay); continue
        return 'uncertain' if r.status_code>=500 else 'rejected'

def run(root=Path('.')):
    out=root/'docs/data'; hist=root/'snapshots/codex_numeric'; path=hist/'teams_delivery.json'
    status=dict(version=VERSION,checked_at=now(),accepted=0,skipped=0,uncertain=0,retryable=0,rejected=0,eligible=0)
    try:
        ledger=load(path) if path.exists() else {}
        if not isinstance(ledger,dict): raise ValueError('Invalid delivery register')
        url=os.getenv('TEAMS_WEBHOOK_URL',''); test=os.getenv('CODEX_TEAMS_TEST','').lower()=='true'; enabled=os.getenv('CODEX_TEAMS_ENABLED','').lower()=='true'
        status.update(test_mode=test,regulatory_enabled=enabled)
        if not url: status['status']='Webhook not configured'; return status
        p=urlsplit(url)
        if p.scheme!='https' or not p.hostname or p.username or p.password: raise ValueError('Invalid webhook URL')
        if test:
            status['test_result']=post(url,card()); status['status']='Test only'; return status
        if not enabled: status['status']='Regulatory delivery disabled'; return status
        v=load(out/'codex_verification_status.json'); n=load(out/'codex_numeric_status.json'); items=load(out/'codex_eligible_alerts.json')
        stamp=datetime.fromisoformat(v['checked_at']); age=(datetime.now(timezone.utc)-stamp).total_seconds()
        if not 0<=age<=1800 or v['checked_at']!=n['checked_at'] or n['status'] not in ('Reference established','Compared; review required') or v['approval_errors'] or v['release_error'] or v['orphan_decisions'] or v['eligible']!=len(items) or v['observed_sha256']!=n['snapshot_sha256']: raise ValueError('Stale or blocked verification')
        status['eligible']=len(items)
        if not items: status['status']='No eligible changes'; return status
        snap=load(hist/(v['observed_sha256']+'.json')); observed=snap['records']
        if digest(observed)!=v['observed_sha256']: raise ValueError('Observed snapshot integrity failure')
        pointer=load(hist/'verified_reference.json')
        if digest(pointer['records'])!=pointer['sha256'] or pointer['sha256']!=v['protected_sha256']: raise ValueError('Protected reference integrity failure')
        releases=[pointer['records']]
        for f in (hist/'verified_releases').glob('*.json'):
            r=load(f)
            if digest(r['records'])!=r['sha256'] or f.stem!=r['sha256']: raise ValueError('Release integrity failure')
            releases.append(r['records'])
        checked=[(check(i,observed,releases),i) for i in items]
        for rid,item in checked:
            if rid in ledger and ledger[rid]['state']!='retryable': status['skipped']+=1; continue
            ledger[rid]={'state':'uncertain','updated_at':now()}; save(path,ledger)
            result=post(url,card(item)); ledger[rid]={'state':result,'updated_at':now()}; save(path,ledger); status[result]+=1
        status['status']='Delivery processed'
    except Exception as e:
        status['status']='Blocked'; status['error_type']=type(e).__name__
    finally: save(out/'codex_teams_status.json',status)
    return status
if __name__=='__main__': print(json.dumps(run(),indent=2))
