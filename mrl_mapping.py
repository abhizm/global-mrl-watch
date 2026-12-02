"""V1.4.1 additive mapping review; never changes legal limits or sends alerts."""
import csv,gzip,json,hashlib,re,itertools
from collections import defaultdict,Counter
from pathlib import Path
from decimal import Decimal
from unified_mrl import norm,number,safe,atomic_json,rows
VERSION='1.4.1'
# Search hints only, not regulatory equivalence or verified CAS assignments.
ALIASES={'chlorpyriphos':'chlorpyrifos','cyazo famid':'cyazofamid','paraquat dichloride':'paraquat'}
COMMODITIES={'cotton seed':'cottonseed','ground nut':'groundnut','soya bean':'soyabean','soybean':'soyabean'}
PARENTS={'rice':'cereals','wheat':'cereals','maize':'cereals','barley':'cereals','apple':'pome fruits','pear':'pome fruits','soyabean':'oilseeds'}
FIELDS='mapping_id evidence_sha256 pesticide commodity authority_a authority_b original_a original_b mrl_a mrl_b unit_a unit_b residue_a residue_b qualifier_a qualifier_b type_a type_b scope_a scope_b freshness_a freshness_b cas_a cas_b commodity_parent confidence_score blockers review_status numerical_difference impact evidence_a evidence_b'.split()
APPROVAL='mapping_id evidence_sha256 decision reviewer_id review_date official_reference review_note'.split()
def sha(x): return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def cas_valid(s):
    if not re.fullmatch(r'\d{2,7}-\d{2}-\d',s): return False
    a=s.replace('-',''); return sum(i*int(v) for i,v in enumerate(reversed(a[:-1]),1))%10==int(a[-1])
def canonical(s,d): return d.get(norm(s),norm(s))
def load_cas(root):
    p=root/'inputs/mapping_cas.csv'; result={}
    if p.exists():
        for r in rows(p):
            k=(r['authority'],norm(r['pesticide'])); v=r['cas'].strip()
            if not cas_valid(v) or not r['reference'].startswith('https://') or k in result: raise ValueError('Invalid or duplicate CAS mapping')
            result[k]=v
    return result
def approvals(root):
    from datetime import date
    from urllib.parse import urlsplit
    p=root/'inputs/mapping_approvals.csv'; out={}
    if p.exists():
        for r in rows(p):
            k=r['mapping_id']; u=urlsplit(r['official_reference']); host=u.hostname or ''
            if k in out or r['decision'] not in ('Approved','Rejected') or not r['reviewer_id'].strip() or not r['review_note'].strip() or date.fromisoformat(r['review_date'])>date.today() or u.scheme!='https' or u.username or not any(host==h or host.endswith('.'+h) for h in ('fao.org','who.int','europa.eu','fssai.gov.in','egazette.gov.in')): raise ValueError('Invalid or duplicate mapping approval')
            out[k]=r
    return out
def pair(a,b,p,c,cas,ledger):
    ca=cas.get((a['authority'],norm(a['pesticide'])),''); cb=cas.get((b['authority'],norm(b['pesticide'])),'')
    blockers=[]; score=100
    for field,penalty in [('pesticide',10),('commodity',10)]:
        if norm(a[field])!=norm(b[field]): score-=penalty
    if ca and cb and ca!=cb: blockers.append('CAS mismatch'); score-=30
    if not ca or not cb: score-=10
    for field in ('residue_definition','unit','qualifier','limit_type'):
        if norm(a[field])!=norm(b[field]) or (field in ('residue_definition','unit','limit_type') and not norm(a[field])): blockers.append(field+' requires review'); score-=15
    if norm(a['unit'])!='mg/kg' or norm(b['unit'])!='mg/kg': blockers.append('Unsupported unit or residue basis')
    if number(a['mrl']) is None or number(b['mrl']) is None: blockers.append('Missing or invalid numerical limit')
    # No automatic legal equivalence; all comparisons remain research only.
    ident=sha([a['authority'],b['authority'],p,c,a['key'],b['key'],a['evidence_locator'],b['evidence_locator']]); evidence=sha([a,b,ca,cb]); approval=ledger.get(ident,{})
    status=approval.get('decision','Pending') if approval.get('evidence_sha256')==evidence else 'Pending'
    diff=''
    if not blockers and status=='Approved': diff=str(number(b['mrl'])-number(a['mrl']))
    impact='Review residue definition, commodity scope, LOQ and LIMS specifications; no automatic update'
    if diff and Decimal(diff)!=0: impact='Different limits: review destination-specific LOQ, method capability and reporting; not a temporal revision'
    r=dict(mapping_id=ident,evidence_sha256=evidence,pesticide=p,commodity=c,original_a=a['pesticide']+' | '+a['commodity'],original_b=b['pesticide']+' | '+b['commodity'],cas_a=ca,cas_b=cb,commodity_parent=PARENTS.get(c,''),confidence_score=max(0,score),blockers='; '.join(blockers),review_status=status,numerical_difference=diff,impact=impact)
    for suffix,x in [('a',a),('b',b)]:
        for dest,src in [('authority','authority'),('mrl','mrl'),('unit','unit'),('residue','residue_definition'),('qualifier','qualifier'),('type','limit_type'),('scope','scope'),('freshness','freshness'),('evidence','evidence_locator')]: r[dest+'_'+suffix]=x[src]
    return r

def run(root=Path('.')):
    out=root/'docs/data'; status=json.loads((out/'unified_status.json').read_text()); counts=Counter(); groups=defaultdict(lambda:defaultdict(list)); cas=load_cas(root); ledger=approvals(root)
    if status.get('status')!='Research export; no legal equivalence established': raise ValueError('Unified source not successful')
    # Index small authorities first, stream EU only for matching names.
    for authority in ('FSSAI','Codex','EU'):
        with gzip.open(out/f'unified_{authority.lower()}.csv.gz','rt',encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                counts[authority]+=1
                if r['scope'] not in ('applicable','observed','reference candidate'): continue
                k=(canonical(r['pesticide'],ALIASES),canonical(r['commodity'],COMMODITIES))
                if authority=='EU' and k not in groups: continue
                if all(k): groups[k][authority].append(r)
    if dict(counts)!=status['counts']: raise ValueError('Source counts differ from unified status')
    seen=set(); stats=Counter(); target=out/'mapping_review.csv'; temp=target.with_suffix('.tmp')
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=FIELDS); w.writeheader()
        for (p,c),g in sorted(groups.items()):
            for a,b in itertools.combinations(sorted(g),2):
                for x,y in itertools.product(g[a],g[b]):
                    r=pair(x,y,p,c,cas,ledger); k=r['mapping_id']
                    if k in seen: continue
                    seen.add(k); stats[r['review_status']]+=1; stats['blocked']+=bool(r['blockers']); stats['numerical_comparisons']+=bool(r['numerical_difference']); w.writerow({k:safe(v) for k,v in r.items()})
    temp.replace(target)
    result=dict(version=VERSION,status='Research mapping only; no legal equivalence or alerts',source_counts=dict(counts),pairs=len(seen),statistics=dict(stats),orphan_decisions=sorted(set(ledger)-seen),alerts_sent=0)
    atomic_json(out/'mapping_status.json',result); return result
if __name__=='__main__':
    try: print(json.dumps(run(),indent=2))
    except Exception as e:
        atomic_json(Path('docs/data/mapping_status.json'),dict(version=VERSION,status='Blocked; previous review may be stale',error=type(e).__name__,alerts_sent=0)); raise
