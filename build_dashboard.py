"""V2.0 static search index. Read-only; no approvals or notifications."""
from rice_scope import rice_category
import csv,gzip,json,hashlib,unicodedata,shutil,tempfile
from pathlib import Path
from collections import Counter,defaultdict

def norm(s): return ' '.join(unicodedata.normalize('NFKC',s).lower().split())
def bucket(s): return hashlib.sha256(s.encode()).hexdigest()[:2]
def dump(p,x): p.write_text(json.dumps(x,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
FIELDS='authority pesticide commodity mrl unit qualifier residue_definition scope limit_type effective_date reference source review freshness evidence_locator'.split()
def build(root=Path('.')):
    data=root/'docs/data'; u=json.loads((data/'unified_status.json').read_text()); e=json.loads((data/'excel_status.json').read_text()); m=json.loads((data/'mapping_status.json').read_text())
    if u['status']!='Research export; no legal equivalence established' or e['status']!='Research workbook generated; no legal approval or alerts' or u['counts']!=e['counts'] or u['counts']!=m['source_counts']: raise ValueError('Upstream status mismatch')
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        t=Path(tmp); counts=Counter(); names={'pesticide':set(),'commodity':set()}; files={}; rice_counts=Counter()
        try:
            for a in ('EU','FSSAI','Codex'):
                with gzip.open(data/f'unified_{a.lower()}.csv.gz','rt',encoding='utf-8-sig',newline='') as f:
                    for r in csv.DictReader(f):
                        if r['authority']!=a: raise ValueError('Authority mismatch')
                        row=[r[k] for k in FIELDS]; counts[a]+=1
                        category=rice_category(r["commodity"])
                        if category:
                            rice_counts[category]+=1
                            if "rice.jsonl" not in files: files["rice.jsonl"]=(t/"rice.jsonl").open("w",encoding="utf-8")
                            files["rice.jsonl"].write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n")
                        for dim in names:
                            key=norm(r[dim]); names[dim].add(key); name=dim+'-'+bucket(key)+'.jsonl'
                            if name not in files: files[name]=(t/name).open('w',encoding='utf-8')
                            files[name].write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
        finally:
            for f in files.values(): f.close()
        if dict(counts)!=u['counts']: raise ValueError('Count mismatch')
        for dim,values in names.items(): dump(t/(dim+'.json'),sorted(values))
        for name in ('mapping_review','unified_history','unified_review'):
            with (data/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f: dump(t/(name+'.json'),list(csv.DictReader(f)))
        dump(t/'manifest.json',dict(version='2.1.0',rice_counts=dict(rice_counts),rice_rows=sum(rice_counts.values()),fields=FIELDS,counts=dict(counts),excel=e,mapping=m,unified=u,files=len(files),status='Research only; no legal approval or alerts'))
        dest=data/'web_index'; old=data/'web_index_previous'
        if old.exists(): shutil.rmtree(old)
        if dest.exists(): dest.rename(old)
        try: shutil.copytree(t,dest)
        except Exception:
            if dest.exists(): shutil.rmtree(dest)
            if old.exists(): old.rename(dest)
            raise
        if old.exists(): shutil.rmtree(old)
    return dict(counts)
if __name__=='__main__': print(build())
