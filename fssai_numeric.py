"""Conservative candidate extraction; never promotes OCR to legal baseline."""
import csv
from collections import defaultdict
import json
import re
from pathlib import Path
from decimal import Decimal

# Only the explicit four-column insecticide table is supported.
# Unknown layouts and ambiguous rows are retained for review, never guessed.
HEADER = re.compile(r'Name of the Insecticide\s+Food\s+Maximum Residue Limit\s*\(MRL\)\s*in mg/kg', re.I)
NUMBER = re.compile(r'^([1-9]\d*)\.\s+(.+)$')
VALUE = re.compile(r'^(.+?)\s+(\d+(?:\.\d+)?)(\s*\*)?\s*$')
FOODS = sorted('Sugarcane|Chilli|Dried Chilli|Rice|Okra|Cabbage|Cotton seed|Cotton seed Oil|Groundnut|Maize|Soya bean|Tomato|Mango|Grapes|Pineapple|Pine apple|Potato|Cucumber|Wheat|Sesamum|Bengal Gram|Cardamom|Apple|Mustard|Pea|Paddy|Tea|Watermelon|Corn'.split('|'), key=len, reverse=True)

VERSION = '1.2.3'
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
        if not line or 'GAZETTE OF INDIA' in line or 'Hkkjr dk' in line or line=='(1) (2) (3) (4)': continue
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
    return f'{len(rows)} unverified candidates from {len(documents)} documents; verified baseline still required'

if __name__ == '__main__':
    print(run())
