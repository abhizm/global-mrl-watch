"""V1.4: read-only aggregation; never modifies authority approvals or sends alerts."""
import csv, gzip, json, hashlib, re, unicodedata, os
from pathlib import Path
from collections import defaultdict, Counter
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
VERSION='1.4.0'
FIELDS='authority key pesticide commodity pesticide_search commodity_search mrl unit qualifier residue_definition scope limit_type effective_date reference source review freshness evidence_locator'.split()
def norm(s): return ' '.join(unicodedata.normalize('NFKC',str(s or '')).casefold().split())
def number(s):
    try:
        d=Decimal(str(s)); return d if d.is_finite() and d>=0 else None
    except (InvalidOperation,ValueError): return None
def safe(s):
    if isinstance(s,(dict,list)): s=json.dumps(s,ensure_ascii=False,sort_keys=True)
    s=str(s if s is not None else '')
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s

def read(p):
    with (gzip.open(p,'rt',encoding='utf-8') if p.suffix=='.gz' else p.open(encoding='utf-8-sig')) as f: return json.load(f)
def rows(p):
    with p.open(encoding='utf-8-sig',newline='') as f: yield from csv.DictReader(f)
def digest(x): return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def atomic_json(p,x):
    t=p.with_suffix('.tmp'); t.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8'); t.replace(p)
def record(authority,key,pesticide,commodity,**kw):
    return dict.fromkeys(FIELDS,'') | dict(authority=authority,key=key,pesticide=pesticide,commodity=commodity,pesticide_search=norm(pesticide),commodity_search=norm(commodity)) | kw

def eu(root,fresh):
    p=root/'snapshots/EU_numeric_v114_api.json.gz'
    for k,g in read(p).items():
        for i,v in enumerate(g['variants']):
            yield record('EU',k,v['pesticide_residue_name'],v['product_name'],mrl=v['mrl'],unit=g['unit'],qualifier=json.dumps({x:v.get(x,'') for x in ('mrl_lod','footnote_text','pesticide_residue_footnote','included_in_annex')},ensure_ascii=False),residue_definition=v['pesticide_residue_name'],scope=g['scope'],limit_type='MRL',effective_date=v['application_date'],reference=v['regulation_number'],source=v['regulation_url'] or g['source'],review='Official API observation; legal review required',freshness=fresh,evidence_locator=f'{p.name}:{k}:{i}')
def fssai(root,fresh):
    p=root/'docs/data/fssai_compendium_candidates.csv'
    for i,r in enumerate(rows(p),2):
        yield record('FSSAI',str(i),r['pesticide'],r['commodity'],mrl=r['mrl'],unit=r['unit'],qualifier=r['qualifier'],residue_definition=' | '.join(filter(None,[r.get('residue_definition'),r.get('subgroup')])),scope='reference candidate',limit_type='MRL',effective_date=r.get('effective_date',''),reference=r['reference'],source=r['source'],review='Candidate; legal review required',freshness=fresh,evidence_locator=f'{p.name}:{i}; PDF page {r.get("line", "")}; SHA {r.get("sha256", "")}')
def codex(root,fresh):
    p=root/'docs/data/codex_numeric_current.csv'
    for i,r in enumerate(rows(p),2):
        yield record('Codex',r['pesticide_id']+'|'+r['commodity_id'],r['pesticide'],r['commodity'],mrl=r['mrl'],unit=r['unit'],qualifier=r['symbols'],residue_definition=r['residue_definition'],scope='observed',limit_type='EMRL' if 'E' in r['symbols'].split() else 'MRL',reference=r['year'],source=r['source'],review='Observation; legal review required',freshness=fresh,evidence_locator=f'{p.name}:{i}')
def freshness(root):
    out=root/'docs/data'; result={a:'Unconfirmed or retained' for a in ('EU','FSSAI','Codex')}
    def recent(s):
        try: return 0 <= (datetime.now(timezone.utc)-datetime.fromisoformat(s)).total_seconds() <= 3600
        except (ValueError,TypeError): return False
    try:
        for r in read(out/'status.json'):
            if r['source']=='EU numeric comparison' and 'records checked' in r['status'] and recent(r['date']): result['EU']='Recent API observation; legal applicability unverified'
    except (OSError,ValueError,KeyError,TypeError): pass
    try:
        s=read(out/'codex_numeric_status.json')
        if s['status'] in ('Reference established','Compared; review required') and recent(s['checked_at']): result['Codex']='Recent database observation; legal applicability unverified'
    except (OSError,ValueError,KeyError,TypeError): pass
    return result

def impact(kind):
    k=norm(kind)
    if 'missing' in k or 'withdraw' in k: return 'Investigate source coverage; do not remove LIMS limits'
    if 'stricter' in k or 'reduc' in k: return 'Review LOQ, method capability, uncertainty and LIMS/report limits'
    if 'relax' in k: return 'Review LIMS/report limits after authorization'
    return 'Review legal applicability, residue definition, units and method scope'

def comparison(groups):
    for (p,c),a in sorted(groups.items()):
        if len(a)<2: continue
        yield {'pesticide_search':p,'commodity_search':c,'authority_values':{k:sorted(v) for k,v in a.items()},'status':'Name match only; equivalence, residue basis and applicability require review'}

def run(root=Path('.')):
    out=root/'docs/data'; out.mkdir(parents=True,exist_ok=True)
    fresh=freshness(root); counts=Counter(); errors={}; matches=defaultdict(lambda:defaultdict(set));
    wb=Workbook(write_only=True)
    def sheet(name,fields):
        ws=wb.create_sheet(name); ws.freeze_panes='A2'; cells=[]
        for f in fields:
            c=WriteOnlyCell(ws,value=f); c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='17364D'); cells.append(c)
        ws.append(cells); return ws
    def append(ws,fields,r): ws.append([safe(r.get(k,''))[:32767] for k in fields])
    summary=sheet('Read me',['Authority','Rows','Source status'])
    summary.append(['Research only','No automatic equivalence or legal approval','Original source files remain authoritative'])
    # Split full CSV by authority; compress to avoid GitHub single-file limits.
    for authority,adapter in [('EU',eu),('FSSAI',fssai),('Codex',codex)]:
        ws=sheet(authority,FIELDS); target=out/f'unified_{authority.lower()}.csv.gz'; temp=target.with_suffix('.tmp')
        try:
            with gzip.open(temp,'wt',encoding='utf-8-sig',newline='') as f:
                w=csv.DictWriter(f,fieldnames=FIELDS); w.writeheader()
                for r in adapter(root,fresh[authority]):
                    counts[authority]+=1; w.writerow({k:safe(r[k]) for k in FIELDS})
                    # Excel contains current-scope research rows; historical EU retained in CSV.
                    if r['scope']!='historical': append(ws,FIELDS,r)
                    if r['scope'] in ('applicable','observed','reference candidate') and number(r['mrl']) is not None:
                        matches[(r['pesticide_search'],r['commodity_search'])][authority].add((r['mrl'],r['unit'],r['qualifier'],r['residue_definition'],r['limit_type']))
            temp.replace(target)
        except Exception as e:
            errors[authority]=type(e).__name__; temp.unlink(missing_ok=True)
        summary.append([authority,counts[authority],fresh[authority] if authority not in errors else 'Failed; partial workbook not published'])
    if errors:
        for ws in wb.worksheets: ws.close()
        status={'version':VERSION,'status':'Blocked; previous exports retained where possible','errors':errors,'counts':dict(counts),'alerts_sent':0}; atomic_json(out/'unified_status.json',status); return status
    compfields=['pesticide_search','commodity_search','authority_values','status']; ws=sheet('Name match review',compfields); n=0
    with (out/'unified_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=compfields); w.writeheader()
        for r in comparison(matches):
            n+=1; append(ws,compfields,r); w.writerow({k:safe(v) for k,v in r.items()})
    fields=['authority','record_type','record_id','classification','impact','review','evidence']; hist=sheet('Change register',fields); queue=sheet('Verification queue',fields); history_count=review_count=0
    sources=[('EU and legacy','history.json','history'),('Codex','codex_change_history.csv','history'),('FSSAI','fssai_change_candidates.json','history'),('Codex','codex_bulk_review.csv','review'),('FSSAI','fssai_baseline_review.csv','review')]
    for typ,ws in [('history',hist),('review',queue)]:
        with (out/f'unified_{typ}.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); seen=set()
            for a,name,t in sources:
                if t!=typ: continue
                p=out/name
                if not p.exists(): continue
                for r in (rows(p) if p.suffix=='.csv' else read(p)):
                    rid=digest([a,name,r]);
                    if rid in seen: continue
                    seen.add(rid); kind=r.get('classification',r.get('type',r.get('review_reason','Review')))
                    item=dict(authority=r.get('authority',a),record_type=typ,record_id=rid,classification=kind,impact=r.get('impact') or r.get('laboratory_impact') or impact(kind),review=r.get('approval_status',r.get('review','Awaiting verification')),evidence=r)
                    append(ws,fields,item); w.writerow({k:safe(v) for k,v in item.items()})
                    if typ=='history': history_count+=1
                    else: review_count+=1
    temp=out/'unified_mrl.tmp.xlsx'; wb.save(temp); temp.replace(out/'unified_mrl.xlsx')
    status=dict(version=VERSION,status='Research export; no legal equivalence established',counts=dict(counts),source_status=fresh,name_match_groups=n,history_rows=history_count,review_rows=review_count,alerts_sent=0,teams_integration='Existing authority-specific delivery only; no duplicate unified delivery',checked_at=datetime.now(timezone.utc).isoformat()); atomic_json(out/'unified_status.json',status); return status
if __name__=='__main__': print(json.dumps(run(),indent=2))
