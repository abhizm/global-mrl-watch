"""Codex numerical watch 1.3.2. Candidate-only; no automatic legal alerts."""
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
VERSION='1.3.2'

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

def regulatory_review(root, rows, g, old, changes, now):
    """Explicit human attestation; no automatic legal conclusions or delivery."""
    from datetime import date
    out=root/'docs/data'; hist=root/'snapshots/codex_numeric'; inp=root/'inputs'
    ledger=inp/'codex_approvals.csv'
    fields=['review_id','evidence_sha256','decision','reviewer_id','review_date','official_reference','review_note']
    decisions={}; errors=[]
    if ledger.exists():
        with ledger.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f)
            if reader.fieldnames!=fields: raise ValueError('Invalid approval ledger header')
            for d in reader:
                k=d['review_id']
                if not k or k in decisions: raise ValueError('Duplicate or empty approval ID')
                decisions[k]=d
    valid,_,_,_=quality(rows)
    valid_keys={r['pesticide_id']+'|'+r['commodity_id'] for r in valid if r['residue_definition']}
    queue=[]; approved={}; eligible=[]; seen=set()
    def add(kind,k,a,b,classification,impact):
        evidence=digest([kind,k,a,b]); rid=digest([kind,k,evidence]); seen.add(rid)
        item=dict(review_id=rid,evidence_sha256=evidence,kind=kind,key=k,classification=classification,impact=impact,previous=a,revised=b,approval_status='Pending')
        d=decisions.get(rid)
        if d:
            try:
                if d['evidence_sha256']!=evidence: raise ValueError('Evidence hash mismatch')
                if d['decision'] not in ('Approve','Reject'): raise ValueError('Invalid decision')
                if not d['reviewer_id'].strip() or not d['review_note'].strip(): raise ValueError('Missing reviewer or evidence note')
                if date.fromisoformat(d['review_date'])>date.fromisoformat(now[:10]): raise ValueError('Future review date')
                p=urlsplit(d['official_reference'])
                if p.scheme!='https' or p.hostname not in ('codex.fao.org','www.fao.org','fao.org') or p.username or p.password or not p.path.strip('/'): raise ValueError('Official reference URL required')
                item['approval_status']='Approved' if d['decision']=='Approve' else 'Rejected'
                item['attestation']=d
            except Exception as e:
                item['approval_status']='Blocked'; errors.append({'review_id':rid,'error':str(e)})
        queue.append(item); return item
    for k in sorted(valid_keys):
        item=add('baseline',k,[],g[k],'Current limit','Review method scope and reporting specification')
        if item['approval_status']=='Approved': approved[k]=item
    pointer=hist/'verified_reference.json'; previous=None
    if pointer.exists():
        previous=json.loads(pointer.read_text()); payload=previous['records']
        if digest(payload)!=previous['sha256']: raise ValueError('Verified reference integrity failure')
    # Compare only to a previously released verified reference for alert eligibility.
    verified_old=previous['records'] if previous else {}
    for c in changes:
        k=c['key']; item=add('change',k,c['previous'],c['revised'],c['classification'],c['impact'])
        if (item['approval_status']=='Approved' and k in approved and k in verified_old
            and verified_old[k]==c['previous'] and c['classification'] in ('Stricter','Relaxed')):
            eligible.append(dict(item,alert_eligible=True,delivery_status='Not sent'))
    # A release is bound to the exact complete observed snapshot and approved dataset.
    approved_records={k:g[k] for k in approved}; dataset_hash=digest(approved_records)
    release=inp/'codex_release.json'; release_applied=False; release_error=''
    orphan=sorted(set(decisions)-seen)
    if release.exists():
        try:
            r=json.loads(release.read_text()); target=digest(g)
            if previous and previous['sha256']==dataset_hash and previous.get('observed_sha256')==target:
                pass
            else:
                if r['observed_sha256']!=target or r['approved_sha256']!=dataset_hash: raise ValueError('Release hash mismatch')
                if r['previous_verified_sha256']!=(previous['sha256'] if previous else None): raise ValueError('Previous release mismatch')
                if errors or not approved_records or not r['reviewer_id'].strip() or not r['review_note'].strip(): raise ValueError('Incomplete release review')
                if date.fromisoformat(r['review_date'])>date.fromisoformat(now[:10]): raise ValueError('Future release date')
                if set(approved_records)!=valid_keys: raise ValueError('All structurally valid keys require approval before release')
                if previous and not set(verified_old)<=set(approved_records): raise ValueError('Removal requires separate withdrawal verification')
                if old is not None and any(x['approval_status']!='Approved' for x in queue if x['kind']=='change'): raise ValueError('All observed changes require approval')
                if any(c['classification'] in ('Missing candidate','Ambiguous variants','Blank MRL review') for c in changes): raise ValueError('Unresolved withdrawal or ambiguous change')
                if quality(rows)[3]: raise ValueError('Conflicting records block release')
                record=dict(records=approved_records,sha256=dataset_hash,observed_sha256=target,release=r)
                save(hist/'verified_releases'/(dataset_hash+'.json'),record)
                save(pointer,record); release_applied=True
                # Do not advance the raw observation reference: preserve full original comparison history.
        except Exception as e: release_error=str(e)
    if errors or release_error: eligible=[]
    cols=['review_id','evidence_sha256','kind','key','classification','impact','previous','revised','approval_status']
    flat=lambda x:dict(x,previous=json.dumps(x['previous'],ensure_ascii=False),revised=json.dumps(x['revised'],ensure_ascii=False))
    write_csv(out/'codex_bulk_review.csv',[flat(x) for x in queue],cols)
    write_csv(out/'codex_approval_template.csv',[dict(review_id=x['review_id'],evidence_sha256=x['evidence_sha256']) for x in queue if x['approval_status']=='Pending'],fields)
    save(out/'codex_eligible_alerts.json',eligible)
    save(out/'codex_verification_status.json',dict(version=VERSION,checked_at=now,review_items=len(queue),approved_keys=len(approved),approved_sha256=dataset_hash,observed_sha256=digest(g),protected_keys=len(approved_records) if release_applied else len(verified_old),protected_sha256=dataset_hash if release_applied else previous['sha256'] if previous else None,approval_errors=errors,orphan_decisions=orphan,release_applied=release_applied,release_error=release_error,eligible=len(eligible),numerical_alerts_enabled=False,status='Human attestation only; no automatic legal verification or delivery'))

def run(root=Path('.')):
    output=root/'docs/data'; history=root/'snapshots/codex_numeric'; baseline=history/'reference.json'; now=datetime.now(timezone.utc).isoformat()
    status=dict(version=VERSION,checked_at=now,source=BASE,alert_eligible=0,numerical_alerts_enabled=False)
    try:
        old=None
        if baseline.exists():
            saved=json.loads(baseline.read_text()); old=saved['records']
            if digest(old)!=saved['sha256']: raise ValueError('Reference integrity failure')
        s=requests.Session(); s.headers['User-Agent']='Global-MRL-Watch/1.3.2 (regulatory research)'; s.mount('https://',HTTPAdapter(max_retries=Retry(total=2,backoff_factor=2,status_forcelist=[429,500,502,503,504],allowed_methods=['GET'])))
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
        observed_path=history/'last_observed.json'
        last=old
        if observed_path.exists():
            prior=json.loads(observed_path.read_text())
            last=prior['records']
            if digest(last)!=prior['sha256']: raise ValueError('Observation integrity failure')
        transitions=compare(last,g) if last is not None else []
        publish_quality(output,history,rows,transitions,now)
        save(output/'codex_numeric_changes.json',changes)
        output.mkdir(parents=True,exist_ok=True); path=output/'codex_numeric_current.csv'; tmp=path.with_suffix('.tmp')
        with tmp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows({k:("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in r.items()} for r in rows)
        tmp.replace(path)
        # Keep initial comparison reference until intentionally reviewed; never silently advance it.
        if old is None: save(baseline,snap)
        regulatory_review(root,rows,g,old,changes,now)
        save(observed_path,snap)
        status.update(status='Reference established' if old is None else 'Compared; review required',rows=len(rows),numeric_rows=sum(bool(r['mrl']) for r in rows),unique_keys=len(g),candidate_changes=len(changes),snapshot_sha256=sha,reference_sha256=digest(old) if old is not None else sha,blank_mrl_rows=sum(not r['mrl'] for r in rows),missing_residue_definition_rows=sum(not r['residue_definition'] for r in rows))
    except Exception as e:
        save(output/'codex_eligible_alerts.json',[])
        save(output/'codex_verification_status.json',dict(version=VERSION,status='Blocked; source or review failure',eligible=0,numerical_alerts_enabled=False,error=str(e)))
        status.update(status='Failed; prior reference retained',error=str(e),candidate_changes=None)
        save(output/'codex_quality_status.json',dict(version=VERSION,checked_at=now,status='Failed; prior CSV outputs may be stale',error=str(e),numerical_alerts_enabled=False))
    save(output/'codex_numeric_status.json',status); print(json.dumps(status,indent=2)); return status
if __name__=='__main__': run()
