"""Conservative candidate extraction; never promotes OCR to legal baseline."""
import csv
from collections import defaultdict
import json
import re
from pathlib import Path
from decimal import Decimal

# Only the explicit four-column insecticide table is supported.
# Unknown layouts and ambiguous rows are retained for review, never guessed.
HEADER = re.compile(r'Name of the Insecticide\s+Food\s+Maximum Residue\s+Limit\s*\(MRL\)\s*in mg/kg', re.I)
NUMBER = re.compile(r'^([1-9]\d*)\.\s+(.+)$')
VALUE = re.compile(r'^(.+?)\s+(\d+(?:\.\d+)?)(\s*\*)?\s*$')
FOODS = sorted('Sugarcane|Chilli|Dried Chilli|Rice|Okra|Cabbage|Cotton seed|Cotton seed Oil|Groundnut|Maize|Soya bean|Tomato|Mango|Grapes|Pineapple|Pine apple|Potato|Cucumber|Wheat|Sesamum|Bengal Gram|Cardamom|Apple|Mustard|Pea|Paddy|Tea|Watermelon|Corn'.split('|'), key=len, reverse=True)

VERSION = '1.2.9'
LIMIT = r'\d+(?:\.\d+)?'
ROW = re.compile(r'^(.+?)\s+('+LIMIT+r'|\$)\s*(\*)?\s*(\((?:shell free basis|carcass fat basis|fat basis|F)\))?\s*$',re.I)
PAIR = re.compile(r'(.+?)\s*(?:-\s*|\s+)('+LIMIT+r')\s*(\*)?(?=\s*(?:,|\band\b|$))',re.I)
FOODS = sorted(set(FOODS + ['Red Gram','Milk and Milk products','Meat and Meat products','Food grains','Milled food grains','Cottonseed','Cottonseed Oil','Wheat grains','Other fruits','Vegetables','Fruits','Black gram','Green gram']),key=len,reverse=True)

def extract(text, issues=None):
    issues = [] if issues is None else issues
    h=HEADER.search(text)
    if not h:
        issues.append('No supported insecticide table heading; scope not determined')
        return
    tail=text[h.end():]
    end=re.search(r'^\s*\*\s*Maximum Residue Limit fixed',tail,re.M|re.I)
    if not end:
        issues.append('Table end not recognized; extraction withheld'); return
    blocks=[]; serial=0
    for n,raw in enumerate(tail[:end.start()].splitlines(),text[:h.end()].count('\n')+1):
        line=' '.join(raw.split())
        if not line or re.fullmatch(r'Version\s*[-–—].*|\d+', line, re.I) or 'GAZETTE OF INDIA' in line or 'Hkkjr dk' in line or line=='(1) (2) (3) (4)': continue
        m=NUMBER.fullmatch(line)
        if m and int(m[1])==serial+1:
            serial+=1; blocks.append((serial,[(n,m[2])]))
        elif blocks: blocks[-1][1].append((n,line))
        else: issues.append(f'Line {n}: {line}')
    if serial!=213: issues.append(f'Last sequential serial: {serial}; expected 213 for known historical table')
    for serial,lines in blocks:
        n,head=lines[0]; rest=lines[1:]; pesticide=head; definition=''; subgroup=''; unit='mg/kg'
        v=ROW.fullmatch(head)
        if v:
            food=next((f for f in FOODS if v[1].lower().endswith(' '+f.lower())),None)
            if not food:
                issues.append(f'Line {n}: ambiguous first row: {head}'); continue
            pesticide=v[1][:-len(food)].strip(); rest=[(n,head[len(pesticide):].strip())]+rest
        else:
            # Consume only explicit unfinished residue definitions, not food rows.
            while rest and (pesticide.count('(')>pesticide.count(')') or pesticide.endswith((' as',' and',' of','-'))):
                if ROW.fullmatch(rest[0][1]): break
                pesticide+=' '+rest.pop(0)[1]
            if pesticide.count('(')>pesticide.count(')'):
                issues.append(f'Line {n}: incomplete residue definition: {pesticide}'); continue
        if '(' in pesticide:
            pesticide,definition=pesticide.split('(',1); pesticide=pesticide.strip(); definition=definition.strip().rstrip(').')
        if serial==64 and 'CS2' in definition: unit='mg CS2/kg'
        def emit(food,value,star,basis,line,evidence):
            return dict(pesticide=pesticide,commodity=food,mrl='' if value=='$' else str(Decimal(value)),qualifier=' '.join(x for x in [star or '',basis or '', '$' if value=='$' else ''] if x),unit=unit,line=line,evidence=evidence,residue_definition=definition,subgroup=subgroup)
        i=0
        while i<len(rest):
            ln,raw=rest[i]; i+=1
            s=re.sub(r'(?<=\d)\.\s+(?=\d)', '.',raw)
            if re.match(r'^\([a-z]\)',s,re.I):
                inline = ROW.fullmatch(s)
                food = next((f for f in FOODS if inline and inline[1].lower().endswith(' '+f.lower())), None)
                if food:
                    subgroup = inline[1][:-len(food)].strip()
                    yield emit(food, inline[2], inline[3], inline[4], ln, raw)
                    continue
                subgroup=s
                while i<len(rest) and subgroup.count('(')>subgroup.count(')') and not ROW.fullmatch(rest[i][1]):
                    subgroup+=' '+rest[i][1]; i+=1
                if serial!=64: issues.append(f'Line {ln}: subgroup requires review: {subgroup}')
                continue
            if re.search(r'\w\s*-\s*\d',s) or s.endswith('-'):
                # Explicit paired values only; retain group context in evidence.
                while i<len(rest) and (s.endswith(('-',',','and')) or not re.search(r'\d\s*\*?$',s)) and (s.endswith(('-',',','and')) or not ROW.fullmatch(rest[i][1])):
                    s+=' '+rest[i][1]; i+=1
                s=re.sub(r'(?<=\d)\s*and\b',' and ',s,flags=re.I)
                s=re.sub(r'^(?:Food grains|Fruit and Vegetables|Fruits|Other fruits|Potatoes and Onions|Milled food grains)\s+(?=\w)', '',s,flags=re.I)
                parts=list(PAIR.finditer(s)); cursor=0; valid=bool(parts)
                for m in parts:
                    if re.sub(r'\band\b|[,\s]','',s[cursor:m.start()],flags=re.I): valid=False
                    cursor=m.end()
                if s[cursor:].strip(): valid=False
                if valid:
                    for m in parts:
                        food=re.sub(r'^(?:and\s+|,\s*)+','',m[1].strip(),flags=re.I)
                        if food and not re.search(r'\d',food): yield emit(food,m[2],m[3],None,ln,raw+' | '+s)
                        else: issues.append(f'Line {ln}: ambiguous paired commodity: {food}')
                    continue
                issues.append(f'Line {ln}: complex paired row: {s}'); continue
            if i<len(rest) and re.fullmatch(LIMIT+r'\*?',rest[i][1]) and not ROW.fullmatch(s):
                s+=' '+rest[i][1]; i+=1
            v=ROW.fullmatch(s)
            if v and not re.search(r'\d|[;:]|\b(?:residue|determined|expressed|metabolite)\b',v[1],re.I):
                yield emit(v[1],v[2],v[3],v[4],ln,raw if raw==s else raw+' | '+s)
            else: issues.append(f'Line {ln}: {raw}')

def run(snapshots=Path('snapshots'), output=Path('docs/data')):
    output.mkdir(parents=True, exist_ok=True)
    rows, documents = [], []
    seen = set()
    for index in sorted(snapshots.glob('FSSAI_*_pdf_index.json')):
        for url, doc in json.loads(index.read_text(encoding='utf-8')).items():
            if not doc.get('relevant') or url in seen:
                continue
            seen.add(url)
            digest = doc['sha256']
            path = snapshots / 'fssai_evidence' / (digest + '.txt')
            issues = []
            found = list(extract(path.read_text(encoding='utf-8'), issues)) if path.exists() else []
            documents.append(dict(source=url, reference=doc.get('title',''), candidates=len(found), unresolved=issues, status='Review required' if path.exists() else 'Evidence missing'))
            for row in found:
                rows.append(dict(**row, source=url, reference=doc.get('title',''), category=doc.get('category',''), effective_date=doc.get('effective_date_candidate',''), sha256=digest, review='Unverified'))
    # Keep regulatory variants separate; never select a winning value automatically.
    groups = defaultdict(list)
    for row in rows:
        key = tuple(' '.join(str(row.get(k, '')).casefold().split()) for k in
                    ('pesticide', 'subgroup', 'residue_definition', 'commodity', 'unit'))
        groups[key].append(row)
    conflicts = []
    for key, variants in groups.items():
        values = {Decimal(r['mrl']) for r in variants if r['mrl']}
        if len(values) > 1:
            conflicts.append(dict(key=key, values=sorted(map(str, values)), evidence=variants))
    (output / 'fssai_conflicts.json').write_text(json.dumps(conflicts, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'fssai_validation_status.json').write_text(json.dumps(dict(version=VERSION, candidates=len(rows), conflict_groups=len(conflicts), unresolved=sum(len(d['unresolved']) for d in documents), verified=0, numerical_alerts_enabled=False), indent=2), encoding='utf-8')
    fields = 'pesticide commodity mrl qualifier unit line evidence residue_definition subgroup source reference category effective_date sha256 review'.split()
    with (output / 'fssai_candidates.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for row in rows:
            w.writerow({k: "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for k,v in row.items()})
    (output / 'fssai_extraction_status.json').write_text(json.dumps(documents, ensure_ascii=False, indent=2), encoding='utf-8')
    compendium_run(rows, snapshots, output, fields)
    return f'{len(rows)} unverified candidates from {len(documents)} documents; verified baseline still required'



def extract_compendium(pdf, issues):
    import pdfplumber
    def clean(s): return ' '.join((s or '').split())
    rows=[]; serial=0; active=False; subgroup=''; start=0
    with pdfplumber.open(pdf) as doc:
        for page_no,page in enumerate(doc.pages,1):
            for table in page.extract_tables():
                for cells in table:
                    if len(cells)!=4: continue
                    a,b,c,d=map(clean,cells)
                    d=re.sub(r"(?<=\d)\.\s+(?=\d)", ".", d)
                    if 'Name of the Insecticide' in b and 'MRL' in d:
                        active=True; continue
                    if not active: continue
                    if a=='(1)': continue
                    m=re.fullmatch(r'(\d+)\.',a)
                    if m:
                        if int(m[1])!=serial+1:
                            raise ValueError(f'Unexpected serial {a} after {serial}, page {page_no}')
                        serial=int(m[1]); subgroup=''; start=len(rows)
                        pesticide,sep,definition=b.partition('(')
                        pesticide=pesticide.strip(); definition=definition.strip().rstrip(').')
                        unit='mg CS2/kg' if 'mg/CS2/kg' in definition else 'mg/kg'
                    elif a: 
                        if serial==213: active=False; break
                        issues.append(f'Page {page_no}: unexpected serial {a}'); continue
                    elif b:
                        if re.match(r'^\([a-z]\)',b,re.I): subgroup=b; substart=len(rows)
                        elif subgroup and b.lower().startswith('resulting from'):
                            subgroup+=' '+b
                            for r in rows[substart:]: r['subgroup']=subgroup
                        else:
                            issues.append(f'Page {page_no}: unexpected pesticide continuation {b}'); continue
                    if not serial: continue
                    evidence=f'PDF page {page_no}; serial {serial}; cells: '+repr(cells)
                    def emit(food,value,qualifier=''):
                        rows.append(dict(pesticide=pesticide,commodity=food,mrl='' if value=='$' else str(Decimal(value)),qualifier='$' if value=='$' else qualifier,unit=unit,line=page_no,evidence=evidence,residue_definition=definition,subgroup=subgroup))
                    v=re.fullmatch(r'(\d+(?:\.\d+)?|\$)\s*(\*?)(?:\s*(\([^)]*\)))?',d)
                    if c and v:
                        emit(c,v[1],' '.join(x for x in (v[2],v[3]) if x)); continue
                    if c and d:
                        s=re.sub(r'(?<=\d)\s*and\b',' and ',d,flags=re.I)
                        s=re.sub(r'(?<=-)\s+(?=\d)','',s)
                        parts=list(PAIR.finditer(s)); cursor=0; parsed=[]
                        for part in parts:
                            if re.sub(r'\band\b|[,\s]','',s[cursor:part.start()],flags=re.I): break
                            food=re.sub(r'^(?:and\s+|,\s*)+','',part[1].strip(),flags=re.I)
                            if not food or re.search(r'\d',food): break
                            parsed.append((food,part[2],part[3] or '')); cursor=part.end()
                        if parsed and len(parsed)==len(parts) and not s[cursor:].strip():
                            for item in parsed: emit(*item)
                            continue
                    if c or d: issues.append(f'Page {page_no}, serial {serial}: {c} | {d}')
                if serial==213: active=False; break
            if serial==213: break
    if serial!=213: raise ValueError(f'Expected 213 serials in supported edition, found {serial}')
    return rows

def comparison_key(r):
    vals=[' '.join(str(r.get(k,'')).casefold().split()) for k in ('pesticide','subgroup','residue_definition','commodity','unit')]
    vals[0]={'cyazo famid':'cyazofamid'}.get(vals[0],vals[0])
    vals[3]=re.sub(r'\bcotton\s*seed\b','cottonseed',vals[3])
    vals[3]=re.sub(r'\bground\s*nut\b','groundnut',vals[3])
    vals[3]=re.sub(r'\bsoya\s*bean\b','soyabean',vals[3])
    vals[2]=re.sub(r'\s*([(),])\s*',r'\1',vals[2]).rstrip(').')
    if vals[0] == "fenvalerate" and vals[2] == "f at soluble residue":
        vals[2] = "fat soluble residue"
    return tuple(vals)

APPROVAL_FIELDS = ['candidate_id','evidence_sha256','decision','reviewer_id','review_date','legal_reference','effective_date','review_note']


def write_csv(target, rows, fields):
    temp=target.with_suffix(target.suffix+'.tmp')
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for r in rows:
            w.writerow({k:"'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for k,v in r.items()})
    temp.replace(target)


def build_review_baseline(rows, gazette, compendium, differences, output, write, approvals_path=Path('inputs/fssai_approvals.csv')):
    """Apply explicit, evidence-bound human decisions; never auto-approve."""
    import hashlib
    from datetime import date
    from urllib.parse import urlparse
    grouped=defaultdict(list)
    for r in rows: grouped[comparison_key(r)].append(r)
    decisions=defaultdict(list)
    errors=[]
    if approvals_path.exists():
        with approvals_path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f)
            if reader.fieldnames != APPROVAL_FIELDS:
                errors.append('Invalid approval CSV header; all approvals withheld')
            else:
                for d in reader:
                    if not any(d.values()): continue
                    if None in d or any(v is None for v in d.values()):
                        errors.append('Malformed approval row'); continue
                    decisions[d['candidate_id'].strip()].append({k:v.strip() for k,v in d.items()})
    baseline=[]; verified=[]; seen=set(); template=[]
    for key,records in sorted(grouped.items()):
        values=compendium[key]; prior=gazette.get(key,set())
        conflict=len(values)>1 or len(prior)>1 or bool(prior and prior!=values)
        reason=('Conflicting source values or qualifiers' if conflict else
                'Non-numerical qualifier' if any(not v[0] for v in values) else
                'Source agreement; legal verification required' if values==prior else
                'Unmatched source; legal verification required')
        for r in records:
            identity=hashlib.sha256(json.dumps([key,r['mrl'],r['qualifier'],r['sha256'],r['evidence']],ensure_ascii=False).encode()).hexdigest()
            evidence_hash=hashlib.sha256(json.dumps([identity,r['source'],r['line'],r['reference'],sorted(prior),sorted(values)],ensure_ascii=False).encode()).hexdigest()
            seen.add(identity)
            dlist=decisions.get(identity,[]); d=dlist[0] if len(dlist)==1 else {}
            state='Pending'; issue=''
            if errors: issue='Approval file invalid'
            elif len(dlist)>1: issue='Duplicate decisions; withheld'
            elif d:
                decision=d['decision'].casefold()
                if decision not in ('','pending','approved','rejected'): issue='Invalid decision'
                elif decision in ('approved','rejected'):
                    try:
                        if d['evidence_sha256']!=evidence_hash: raise ValueError('Evidence or source comparison changed')
                        if not d['reviewer_id'] or not d['review_note']: raise ValueError('Reviewer ID and review note required')
                        if date.fromisoformat(d['review_date'])>date.today(): raise ValueError('Future review date')
                        if decision=='approved':
                            if conflict: raise ValueError('Unresolved source conflict')
                            if not r['mrl'] or not Decimal(r['mrl']).is_finite() or Decimal(r['mrl'])<0: raise ValueError('Non-numerical or invalid limit')
                            u=urlparse(d['legal_reference'])
                            if u.scheme!='https' or u.hostname not in ('fssai.gov.in','www.fssai.gov.in','egazette.gov.in','www.egazette.gov.in'): raise ValueError('Official legal reference URL required')
                            if date.fromisoformat(d['effective_date'])>date.today(): raise ValueError('Limit not yet effective')
                        state=decision.title()
                    except (ValueError,ArithmeticError) as exc: issue=str(exc)
            if issue: state='Blocked'
            row=dict(r,candidate_id=identity,evidence_sha256=evidence_hash,comparison_key=json.dumps(key,ensure_ascii=False),review_reason=reason,gazette_values=json.dumps(sorted(prior)),approval_status=state,approval_issue=issue,reviewer_id=d.get('reviewer_id',''),review_date=d.get('review_date',''),legal_reference=d.get('legal_reference',''),approved_effective_date=d.get('effective_date',''),review_note=d.get('review_note',''))
            baseline.append(row)
            template.append(dict(candidate_id=identity,evidence_sha256=evidence_hash,decision='',reviewer_id='',review_date='',legal_reference='',effective_date='',review_note=''))
            if state=='Approved': verified.append(dict(row,effective_date=d['effective_date'],review='Human approved; legal reference not independently validated'))
    fields=list(baseline[0]) if baseline else []
    write_csv(output/'fssai_baseline_review.csv',baseline,fields)
    write_csv(output/'fssai_approval_template.csv',template,APPROVAL_FIELDS)
    write_csv(output/'fssai_verified_baseline.csv',verified,fields)
    counts={state:sum(r['approval_status']==state for r in baseline) for state in ('Pending','Approved','Rejected','Blocked')}
    write('fssai_baseline_status.json',dict(version=VERSION,candidates=len(baseline),unique_keys=len(grouped),source_agreement_keys=sum(gazette.get(k,set())==v for k,v in compendium.items()),difference_groups=len(differences),verified=len(verified),approval_counts=counts,orphan_decisions=sorted(set(decisions)-seen),approval_errors=errors,numerical_alerts_enabled=False,status='Human review records only; legal validity and freshness not independently verified',note='Edit inputs/fssai_approvals.csv only; generated outputs are overwritten.'))

    return baseline, verified, errors

COMPENDIUM_SEED = 'https://fssai.gov.in/upload/uploadfiles/files/Comp_Contaminants_Regulations_03_02_2026_IX.pdf'
DISCOVERY = 'https://www.fssai.gov.in/food-law/regulations'

def compendium_run(gazette, snapshots, output, fields):
    import hashlib
    import subprocess
    import tempfile
    from urllib.parse import urljoin, urlparse
    status = dict(version=VERSION, verified=0, numerical_alerts_enabled=False, discovery='not completed')
    def official(url):
        p = urlparse(url)
        return p.scheme == 'https' and p.hostname in ('fssai.gov.in','www.fssai.gov.in','stg-old.fssai.gov.in')
    def write(name, data):
        target = output / name
        temp = target.with_suffix(target.suffix + '.tmp')
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(target)
    try:
        import requests
        from bs4 import BeautifulSoup
        urls = {COMPENDIUM_SEED}
        try:
            response = requests.get(DISCOVERY, timeout=30)
            response.raise_for_status()
            def collect(base, html):
                for a in BeautifulSoup(html, 'html.parser').select('a[href]'):
                    u = urljoin(base, a['href'])
                    if official(u) and re.search(r'comp[^/]*contaminant[^/]*\.pdf$',urlparse(u).path,re.I):
                        urls.add(u)
            collect(response.url,response.text)
            if len(urls)==1:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(headless=True)
                    page=browser.new_page()
                    page.goto(DISCOVERY,wait_until='domcontentloaded',timeout=45000)
                    page.wait_for_timeout(3000)
                    collect(page.url,page.content())
                    browser.close()
            status['discovery']='additional links found' if len(urls)>1 else 'seed only; discovery coverage unconfirmed'
        except Exception as exc:
            status['discovery']='seed fallback: '+str(exc)[:300]
        status['discovered_urls']=sorted(urls)
        # Do not silently select a new edition by filename or guess effective dates.
        url=COMPENDIUM_SEED
        status['source']=url
        data = None
        errors = []
        for candidate in (url, url.replace('https://fssai.gov.in/', 'https://www.fssai.gov.in/')):
            try:
                with requests.get(candidate, timeout=45, stream=True) as response:
                    response.raise_for_status()
                    if not official(response.url): raise ValueError('Unexpected redirect')
                    buf = bytearray()
                    for chunk in response.iter_content(65536):
                        buf.extend(chunk)
                        if len(buf)>30*1024*1024: raise ValueError('PDF exceeds size limit')
                    if not buf.startswith(b'%PDF-'): raise ValueError('Not a PDF')
                    data = bytes(buf)
                    status['download_method']='official HTTP'
                    break
            except Exception as exc:
                errors.append(str(exc)[:300])
        if data is None:
            try:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(headless=True)
                    try:
                        response=browser.new_context().request.get(url,timeout=45000)
                        if not response.ok or not official(response.url): raise ValueError('Browser PDF request failed')
                        buf=response.body()
                        if len(buf)>30*1024*1024 or not buf.startswith(b'%PDF-'): raise ValueError('Invalid browser PDF')
                        data=buf
                        status['download_method']='official browser request'
                    finally: browser.close()
            except Exception as exc:
                errors.append(type(exc).__name__+': browser PDF retrieval failed')
        if data is None:
            local = Path('inputs') / 'Comp_Contaminants_Regulations_03_02_2026_IX.pdf'
            cached = snapshots / 'fssai_compendium' / 'last_success.pdf'
            for path in (local, cached):
                if path.is_file() and path.stat().st_size <= 30*1024*1024:
                    buf = path.read_bytes()
                    if buf.startswith(b'%PDF-'):
                        data = buf
                        status['download_method']='local reference' if path == local else 'cached reference'
                        break
        status['download_errors']=errors
        status['freshness_confirmed']=False  # Fetching the pinned edition does not establish latest revision.
        if data is None: raise ValueError('No valid online or local PDF available')
        digest=hashlib.sha256(data).hexdigest()
        cache=snapshots/'fssai_compendium'; cache.mkdir(parents=True,exist_ok=True)
        previous=cache/'last_success.json'
        old=json.loads(previous.read_text()) if previous.exists() else {}
        status.update(sha256=digest, previous_sha256=old.get('sha256'), revision_detected=bool(old.get('sha256') and old['sha256']!=digest))
        with tempfile.TemporaryDirectory() as tmp:
            pdf=Path(tmp)/'source.pdf'; pdf.write_bytes(data)
            text=subprocess.run(['pdftotext','-layout',str(pdf),'-'],check=True,capture_output=True,timeout=120).stdout.decode('utf-8')
            issues=[]
            rows=extract_compendium(pdf,issues)
        status.update(candidates=len(rows), unresolved=issues)
        if not rows or issues: raise ValueError('Compendium extraction incomplete; approvals withheld')
        if old.get('candidates',0) and len(rows)<old['candidates']*.95: raise ValueError('Candidate count fell by more than 5%; prior results preserved')
        rows=[dict(**r,source=url,reference='FSSAI Compendium Version IX (03.02.2026)',category='Compendium reference candidate',effective_date='',sha256=digest,review='Unverified') for r in rows]
        def group(records):
            result=defaultdict(set)
            for r in records:
                key=comparison_key(r)
                result[key].add((str(Decimal(r['mrl']).normalize()) if r['mrl'] else '',r['qualifier']))
            return result
        a,b=group(gazette),group(rows)
        differences=[dict(key=k,gazette=sorted(a.get(k,set())),compendium=sorted(b.get(k,set())),difference_type=('both sources differ' if k in a and k in b else 'unmatched source key'),status='Review required; not a regulatory change') for k in sorted(a.keys()|b.keys()) if a.get(k,set())!=b.get(k,set())]
        with (output/'fssai_compendium_candidates.csv.tmp').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
            for r in rows: w.writerow({k:"'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for k,v in r.items()})
        (output/'fssai_compendium_candidates.csv.tmp').replace(output/'fssai_compendium_candidates.csv')
        write('fssai_compendium_comparison.json',differences)
        review, verified, approval_errors = build_review_baseline(rows, a, b, differences, output, write)
        safe_changes(review, verified, approval_errors, status, snapshots, output, write)
        (cache/(digest+'.txt')).write_text(text,encoding='utf-8')
        (cache/'last_success.pdf').write_bytes(data)
        previous.write_text(json.dumps(dict(sha256=digest,candidates=len(rows))),encoding='utf-8')
        status.update(status='Extracted; review required', difference_groups=len(differences))
    except Exception as exc:
        status.update(status='Failed; prior candidate results retained if available',error=str(exc)[:500])
        write('fssai_change_status.json',dict(version=VERSION,status='Blocked: extraction failure',numerical_alerts_enabled=False,eligible=0))
        write('fssai_change_candidates.json',[])
        write('fssai_eligible_alerts.json',[])
        write_csv(output/'fssai_verified_baseline.csv',[],['candidate_id','review'])
        write('fssai_baseline_status.json',dict(version=VERSION,verified=0,numerical_alerts_enabled=False,status='Extraction failed; approvals withheld',error=str(exc)[:500]))
    write('fssai_compendium_status.json',status)


def safe_changes(review, verified, approval_errors, source, snapshots, output, write):
    """Compare against an explicitly released, immutable human-reviewed snapshot.
    Never infer withdrawal from absence or send alerts from a pinned compendium.
    """
    import hashlib
    from datetime import date
    from urllib.parse import urlparse
    def digest(obj):
        return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    def record(r):
        return {k:r[k] for k in ('comparison_key','pesticide','commodity','unit','mrl','qualifier','candidate_id','evidence_sha256','legal_reference','effective_date','sha256')}
    current={}
    for r in verified:
        k=r['comparison_key']; item=record(r)
        if k in current and current[k]!=item: raise ValueError('Duplicate approved comparison key')
        current[k]=item
    store=snapshots/'fssai_protected'; store.mkdir(parents=True,exist_ok=True)
    pointer=store/'active.json'; old={}; active=None
    if pointer.exists():
        active=json.loads(pointer.read_text())['sha256']
        if not re.fullmatch('[a-f0-9]{64}',active): raise ValueError('Invalid baseline pointer')
        old=json.loads((store/(active+'.json')).read_text())
        if digest(old)!=active: raise ValueError('Protected baseline integrity failure')
    proposed=digest(current)
    # A release is explicit and bound to the exact approved dataset. Initial or
    # subsequent release never deletes existing keys or silently shrinks coverage.
    release_path=Path('inputs/fssai_baseline_release.json')
    release_error=''; released=False
    changes=[]
    bykey=defaultdict(list)
    for r in review: bykey[r['comparison_key']].append(r)
    for k in sorted(set(old)|set(bykey)):
        before=old.get(k); candidates=bykey.get(k,[])
        variants=sorted({(r['mrl'],r['qualifier']) for r in candidates})
        after=current.get(k)
        if before and variants and all(v[0] and Decimal(v[0])==Decimal(before['mrl']) and v[1]==before['qualifier'] for v in variants): continue
        if not before and not active: continue
        if not before: kind='New candidate'; impact='Review new testing specification and scope'
        elif not candidates: kind='Missing candidate'; impact='Investigate coverage; do not remove LIMS limit'
        elif len(variants)!=1 or not variants[0][0]: kind='Ambiguous'; impact='Resolve conflicting values or qualifiers'
        elif variants[0][1]!=before['qualifier']: kind='Qualifier changed'; impact='Review residue basis, reporting and footnotes'
        else:
            delta=Decimal(variants[0][0])-Decimal(before['mrl'])
            kind='Stricter' if delta<0 else 'Relaxed' if delta>0 else 'Unchanged'
            impact='Review LOQ, method capability, LIMS and report limits' if delta<0 else 'Review LIMS and report specifications'
        changes.append(dict(comparison_key=k,old_mrl=before['mrl'] if before else None,old_qualifier=before['qualifier'] if before else None,new_variants=variants,unit=(before or candidates[0])['unit'],classification=kind,laboratory_impact=impact,human_approved=bool(after),eligible=False,eligibility_reason='Current source freshness and legal change not independently established',candidate_ids=[r['candidate_id'] for r in candidates]))
    if release_path.exists():
        try:
            release=json.loads(release_path.read_text())
            if release.get('approved_dataset_sha256')==active and active: pass # already applied
            else:
                if approval_errors or any(r['approval_status']=='Blocked' for r in review): raise ValueError('Approval errors or blocked decisions')
                if not current or release.get('approved_dataset_sha256')!=proposed: raise ValueError('Release hash does not match nonempty approved dataset')
                if release.get('previous_baseline_sha256')!=active: raise ValueError('Release previous hash mismatch')
                if not release.get('reviewer_id','').strip() or not release.get('review_note','').strip(): raise ValueError('Release reviewer and note required')
                if date.fromisoformat(release['review_date'])>date.today(): raise ValueError('Future release date')
                if not set(old)<=set(current): raise ValueError('Release would remove protected keys')
                if active and any(old[k]!=current[k] for k in old): raise ValueError('Existing protected records cannot be replaced until legal change verification is implemented')
                target=store/(proposed+'.json')
                if target.exists() and digest(json.loads(target.read_text()))!=proposed: raise ValueError('Existing snapshot integrity failure')
                if not target.exists(): target.write_text(json.dumps(current,ensure_ascii=False,indent=2),encoding='utf-8')
                temp=pointer.with_suffix('.tmp'); temp.write_text(json.dumps({'sha256':proposed})); temp.replace(pointer)
                active=proposed; released=True
        except (ValueError,KeyError,TypeError,AttributeError) as exc: release_error=str(exc)
    write('fssai_change_candidates.json',changes)
    write('fssai_eligible_alerts.json',[])
    write('fssai_change_status.json',dict(version=VERSION,protected_baseline_sha256=active,protected_keys=len(current) if released else len(old),approved_dataset_sha256=proposed,approved_keys=len(current),candidate_changes=len(changes),eligible=0,numerical_alerts_enabled=False,source_freshness_confirmed=bool(source.get('freshness_confirmed')),download_method=source.get('download_method'),release_applied=released,release_error=release_error,status='Review only; no verified alert delivery'))
    # Prioritized bulk queue; decisions still belong exclusively in inputs.
    priority={'Conflicting source values or qualifiers':0,'Non-numerical qualifier':1,'Unmatched source; legal verification required':2,'Source agreement; legal verification required':3}
    ordered=sorted(review,key=lambda r:(priority.get(r['review_reason'],4),r['pesticide'],r['commodity']))
    if ordered: write_csv(output/'fssai_bulk_review.csv',ordered,list(ordered[0]))


if __name__ == '__main__':
    print(run())
