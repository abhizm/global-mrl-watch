"""Conservative candidate extraction; never promotes OCR to legal baseline."""
import csv
import json
import re
from pathlib import Path
from decimal import Decimal

# Explicit three-column rows only. Multi-line/merged tables need review.
ROW = re.compile(r'^\s*(?:\d+[.)]?\s+)?([A-Za-z][A-Za-z0-9 ()/,\-]+?)\s{2,}([A-Za-z][A-Za-z0-9 ()/,\-]+?)\s{2,}(\d+(?:\.\d+)?)(\s*\*)?\s*(mg\s*/\s*kg|ppm)?\s*$', re.I)

def extract(text):
    active = False
    unit = ''
    for n, line in enumerate(text.splitlines(), 1):
        if re.search(r'pesticide|insecticide', line, re.I) and re.search(r'commodity|food|residue|limit', line, re.I):
            active = True
            unit = 'mg/kg' if re.search(r'mg\s*/\s*kg|\bppm\b', line, re.I) else ''
        if re.search(r'antibiotic|heavy metals|mycotoxin', line, re.I):
            active = False
        if not active:
            continue
        if re.search(r'\b(?:limit|mrl|residue)\b', line, re.I) and re.search(r'mg\s*/\s*kg|\bppm\b', line, re.I):
            unit = 'mg/kg'
        m = ROW.fullmatch(line)
        if m and (m[5] or unit):
            yield dict(pesticide=m[1].strip(), commodity=m[2].strip(), mrl=str(Decimal(m[3])), qualifier='*' if m[4] else '', unit='mg/kg', line=n, evidence=line.strip())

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
            found = list(extract(path.read_text(encoding='utf-8'))) if path.exists() else []
            documents.append(dict(source=url, reference=doc.get('title',''), candidates=len(found), status='Review required' if path.exists() else 'Evidence missing'))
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
