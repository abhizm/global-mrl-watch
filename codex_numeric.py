"""Codex numerical watch 1.3.1. Candidate-only; no automatic legal alerts."""
import csv, hashlib, json, re, time, os
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urljoin, urlsplit, parse_qs
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
BASE='https://codex.fao.org/codex-texts/codex-online-databases/pesticides-residues/pesticide-index'
VERSION='1.3.1'

def clean(s): return ' '.join(s.split())
def digest(x): return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp'); tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8'); tmp.replace(path)
def official(url):
    p=urlsplit(url)
    if p.scheme!='https' or p.hostname!='codex.fao.org': raise ValueError('Unexpected source '+url)
    return url

def index(html):
    result={}
    for a in BeautifulSoup(html,'html.parser').select('a[href]'):
        url=urljoin(BASE+'/',a['href']); p=urlsplit(url)
        if not p.path.endswith('/pesticide-details'): continue
        m=re.fullmatch(r'(.+)\s+\((\d+)\)',clean(a.get_text(' ')))
        if not m: raise ValueError('Unrecognized pesticide link')
        k=str(int(m[2])); row=(m[1],official(url))
        if k in result and result[k]!=row: raise ValueError('Conflicting pesticide ID '+k)
        result[k]=row
    return result

def parse_detail(html,pid,name,url):
    soup=BeautifulSoup(html,'html.parser')
    if not any(re.match(r'^0*'+re.escape(pid)+r'\s*[-–]\s*',clean(h.get_text(' '))) for h in soup.select('h1,h2,h3,h4')): raise ValueError('Pesticide heading missing: '+pid)
    tables=[]
    for t in soup.select('table'):
        headers=[clean(x.get_text(' ')).lower() for x in t.select('tr')[0].find_all(['th','td'],recursive=False)] if t.select('tr') else []
        if {'commodities','mrl','year','symbols','notes'} <= set(headers): tables.append((t,headers))
    if len(tables)!=1: raise ValueError('Expected one MRL table: '+pid)
    t,h=tables[0]; out=[]
    # Preserve the full visible residue-definition paragraph where exposed.
    defs=[clean(x.get_text(' ')) for x in soup.select('p,li,div') if clean(x.get_text(' ')).lower().startswith('residue definition:') and not x.find(['p','div','li'])]
    definition=' | '.join(dict.fromkeys(defs))
    for tr in t.select('tr')[1:]:
        cells=tr.find_all(['td','th'],recursive=False)
        if len(cells)!=len(h): raise ValueError('Unexpected table row shape: '+pid)
        d=dict(zip(h,cells)); val=lambda k: clean(d[k].get_text(' '))
        commodity=val('commodities'); raw=val('mrl'); a=d['commodities'].find('a',href=True)
        if not commodity or not a: raise ValueError('Missing commodity link: '+pid)
        cu=official(urljoin(url,a['href'])); cid=parse_qs(urlsplit(cu).query).get('commodityId',[''])[0]
        if not cid: raise ValueError('Missing commodity identifier')
        m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*mg\s*/\s*kg',raw,re.I)
        if raw and not m: raise ValueError('Unknown MRL format: '+raw)
        out.append(dict(pesticide_id=pid,pesticide=name,commodity_id=cid,commodity=commodity,mrl=str(Decimal(m[1]).normalize()) if m else '',unit='mg/kg' if m else '',year=val('year'),symbols=val('symbols'),notes=val('notes'),residue_definition=definition,source=url,commodity_source=cu,raw_mrl=raw))
    if not out: raise ValueError('Empty MRL table: '+pid)
    return out

def groups(rows):
    out={}
    for r in rows:
        k=r['pesticide_id']+'|'+r['commodity_id']; v={a:b for a,b in r.items() if a not in ('source','commodity_source','raw_mrl')}
        if v not in out.setdefault(k,[]): out[k].append(v)
    return {k:sorted(v,key=lambda r:json.dumps(r,sort_keys=True)) for k,v in out.items()}
def limit_type(r):
    # E is the Codex EMRL symbol; preserve all other symbols verbatim.
    return 'EMRL' if 'E' in r['symbols'].split() else 'MRL'

def signature(r):
    return (str(Decimal(r['mrl']).normalize()) if r['mrl'] else '', r['unit'],
            limit_type(r), r['symbols'], r['notes'], r['residue_definition'])

def quality(rows):
    buckets={}
    for r in rows:
        buckets.setdefault(r['pesticide_id']+'|'+r['commodity_id'],[]).append(r)
    valid=[]; duplicates=[]; blanks=[]; conflicts=[]
    for k,rs in sorted(buckets.items()):
        if len(rs)>1: duplicates.extend(rs)
        blanks.extend(r for r in rs if not r['mrl'])
        sigs={signature(r) for r in rs}
        if len(sigs)>1: conflicts.extend(rs); continue
        if not rs[0]['mrl']: continue
        r=dict(rs[0]); r['limit_type']=limit_type(r)
        r['adoption_years']=json.dumps(sorted({x['year'] for x in rs}))
        r['evidence_count']=len(rs); valid.append(r)
    return valid,duplicates,blanks,conflicts

def compare(old,new):
    changes=[]
    for k in sorted(old.keys()|new.keys()):
        a,b=old.get(k,[]),new.get(k,[])
        if a==b: continue
        kind='Metadata or scope changed'; impact='Review commodity scope and reporting rules'
        sa,sb={signature(r) for r in a},{signature(r) for r in b}
        if not a: kind='New candidate'
        elif not b: kind='Missing candidate'; impact='Verify withdrawal; retain existing specification'
        elif len(sa)!=1 or len(sb)!=1: kind='Ambiguous variants'
        elif not a[0]['mrl'] or not b[0]['mrl']: kind='Blank MRL review'
        elif sa==sb:
            if {r['year'] for r in a}!={r['year'] for r in b}: kind='Adoption year changed'
        elif a[0]['residue_definition']!=b[0]['residue_definition']: kind='Residue definition changed'
        elif next(iter(sa))[1:]!=next(iter(sb))[1:]: kind='Qualifier, unit or scope changed'
        else:
            x,y=Decimal(a[0]['mrl']),Decimal(b[0]['mrl'])
            if y<x: kind='Stricter'; impact='Review LOQ, method capability, LIMS and report limits'
            elif y>x: kind='Relaxed'; impact='Review LIMS and report limits after verification'
        changes.append(dict(key=k,classification=kind,previous=a,revised=b,impact=impact,review='Awaiting verification',alert_eligible=False))
    return changes

def write_csv(path,rows,fields):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader()
        for r in rows:
            w.writerow({k:("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in r.items()})
    tmp.replace(path)

def publish_quality(output,history,rows,changes,now):
    valid,dups,blanks,conflicts=quality(rows); fields=list(rows[0])
    for name,records,cols in [('numeric_validated',valid,fields+['limit_type','adoption_years','evidence_count']),('duplicate_records',dups,fields),('blank_mrl',blanks,fields),('conflicting_records',conflicts,fields)]:
        write_csv(output/('codex_'+name+'.csv'),records,cols)
    ledger=history/'change_history.json'; entries=json.loads(ledger.read_text()) if ledger.exists() else {}
    for c in changes:
        cid=digest([c['key'],c['previous'],c['revised']]); entries.setdefault(cid,dict(c,change_id=cid,first_seen=now))
    save(ledger,entries)
    cols=['change_id','first_seen','key','classification','previous','revised','impact','review','alert_eligible']
    flat=lambda c: dict(c,previous=json.dumps(c['previous'],ensure_ascii=False),revised=json.dumps(c['revised'],ensure_ascii=False))
    write_csv(output/'codex_change_history.csv',[flat(c) for c in entries.values()],cols)
    write_csv(output/'codex_pending_review.csv',[flat(dict(c,change_id=digest([c['key'],c['previous'],c['revised']]),first_seen=entries[digest([c['key'],c['previous'],c['revised']])]['first_seen'])) for c in changes],cols)
    q=dict(version=VERSION,checked_at=now,rows=len(rows),unique_keys=len(groups(rows)),validated_numeric_keys=len(valid),duplicate_keys=len({r['pesticide_id']+'|'+r['commodity_id'] for r in dups}),blank_mrl_rows=len(blanks),conflicting_keys=len({r['pesticide_id']+'|'+r['commodity_id'] for r in conflicts}),emrl_keys=sum(r['limit_type']=='EMRL' for r in valid),missing_residue_definition_rows=sum(not r['residue_definition'] for r in rows),historical_changes=len(entries),numerical_alerts_enabled=False,status='Structural validation only; legal review required')
    save(output/'codex_quality_status.json',q); return q

def validate(rows,idx,old=None):
    g=groups(rows); numeric=sum(bool(r['mrl']) for r in rows)
    if len(idx)<200 or numeric<6500: raise ValueError(f'Coverage below initial guard: {len(idx)} pesticides, {numeric} numerical rows')
    if {r['pesticide_id'] for r in rows}!=set(idx): raise ValueError('Incomplete pesticide coverage')
    if old and (len(g)<len(old)*.98 or not {k.split('|')[0] for k in old} <= {k.split('|')[0] for k in g}): raise ValueError('Coverage decreased; manual review required')
    return g

def run(root=Path('.')):
    output=root/'docs/data'; history=root/'snapshots/codex_numeric'; baseline=history/'reference.json'; now=datetime.now(timezone.utc).isoformat()
    status=dict(version=VERSION,checked_at=now,source=BASE,alert_eligible=0,numerical_alerts_enabled=False)
    try:
        old=None
        if baseline.exists():
            saved=json.loads(baseline.read_text()); old=saved['records']
            if digest(old)!=saved['sha256']: raise ValueError('Reference integrity failure')
        s=requests.Session(); s.headers['User-Agent']='Global-MRL-Watch/1.3.1 (regulatory research)'; s.mount('https://',HTTPAdapter(max_retries=Retry(total=2,backoff_factor=2,status_forcelist=[429,500,502,503,504],allowed_methods=['GET'])))
        def get(u):
            r=s.get(official(u),timeout=(15,60)); r.raise_for_status(); official(r.url); return r.text
        idx=index(get(BASE)); status['pesticides_discovered']=len(idx)
        if len(idx)<200: raise ValueError('Incomplete pesticide index')
        rows=[]
        for pid,(name,url) in idx.items():
            rows.extend(parse_detail(get(url),pid,name,url)); time.sleep(.5)
        if index(get(BASE))!=idx: raise ValueError('Index changed during retrieval')
        g=validate(rows,idx,old); sha=digest(g); changes=compare(old,g) if old is not None else []
        snap=dict(sha256=sha,records=g,source=BASE,observed_at=now)
        if not (history/(sha+'.json')).exists(): save(history/(sha+'.json'),snap)
        publish_quality(output,history,rows,changes,now)
        save(output/'codex_numeric_changes.json',changes)
        output.mkdir(parents=True,exist_ok=True); path=output/'codex_numeric_current.csv'; tmp=path.with_suffix('.tmp')
        with tmp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows({k:("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in r.items()} for r in rows)
        tmp.replace(path)
        # Keep initial comparison reference until intentionally reviewed; never silently advance it.
        if old is None: save(baseline,snap)
        status.update(status='Reference established' if old is None else 'Compared; review required',rows=len(rows),numeric_rows=sum(bool(r['mrl']) for r in rows),unique_keys=len(g),candidate_changes=len(changes),snapshot_sha256=sha,reference_sha256=digest(old) if old is not None else sha,blank_mrl_rows=sum(not r['mrl'] for r in rows),missing_residue_definition_rows=sum(not r['residue_definition'] for r in rows))
    except Exception as e:
        status.update(status='Failed; prior reference retained',error=str(e),candidate_changes=None)
        save(output/'codex_quality_status.json',dict(version=VERSION,checked_at=now,status='Failed; prior CSV outputs may be stale',error=str(e),numerical_alerts_enabled=False))
    save(output/'codex_numeric_status.json',status); print(json.dumps(status,indent=2)); return status
if __name__=='__main__': run()
