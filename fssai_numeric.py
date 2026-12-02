"""Conservative candidate extraction; never promotes OCR to legal baseline."""
import csv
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

def extract(text, issues=None):
    issues = [] if issues is None else issues
    h = HEADER.search(text)
    if not h:
        issues.append('No supported insecticide table heading')
        return
    tail = text[h.end():]
    end = re.search(r'^\s*\*\s*Maximum Residue Limit fixed', tail, re.M|re.I)
    if not end:
        issues.append('Table end not recognized; extraction withheld')
        return
    pesticide = ''; serial = 0; pending = []
    def row(food, value, star, n, evidence):
        return dict(pesticide=pesticide, commodity=food, mrl=str(Decimal(value)), qualifier='*' if star else '', unit='mg/kg', line=n, evidence=evidence)
    for n, raw in enumerate(tail[:end.start()].splitlines(), text[:h.end()].count('\n')+1):
        line = ' '.join(raw.split())
        if not line or 'GAZETTE OF INDIA' in line or 'Hkkjr dk' in line or line == '(1) (2) (3) (4)': continue
        m = NUMBER.fullmatch(line)
        if m and int(m[1]) == serial+1:
            if pending: issues.append(f'Unresolved text before serial {m[1]}: '+ ' | '.join(pending))
            pending=[]; serial=int(m[1]); pesticide=''
            v=VALUE.fullmatch(m[2])
            if v:
                for food in FOODS:
                    if v[1].endswith(' '+food):
                        pesticide=v[1][:-len(food)].strip()
                        yield row(food,v[2],v[3],n,line)
                        break
                if not pesticide: issues.append(f'Line {n}: ambiguous first row: {line}')
            else: pesticide=m[2]; pending=[line] if '(' in pesticide or pesticide.endswith(('as','and','-','of')) else []
            continue
        v=VALUE.fullmatch(line)
        if v and pesticide and not pending and not re.search(r'\d|[;:]|\b(?:residue|determined|expressed|metabolite)\b',v[1],re.I):
            yield row(v[1],v[2],v[3],n,line)
        else:
            issues.append(f'Line {n}: {line}')
            # Ambiguous continuation may be part of a residue definition.
            if not v and pesticide: pending.append(line)
    if serial != 213: issues.append(f'Last sequential serial: {serial}; expected 213 for known historical table')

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
    fields = 'pesticide commodity mrl qualifier unit line evidence source reference category effective_date sha256 review'.split()
    with (output / 'fssai_candidates.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for row in rows:
            w.writerow({k: "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for k,v in row.items()})
    (output / 'fssai_extraction_status.json').write_text(json.dumps(documents, ensure_ascii=False, indent=2), encoding='utf-8')
    return f'{len(rows)} unverified candidates from {len(documents)} documents; verified baseline still required'

if __name__ == '__main__':
    print(run())
