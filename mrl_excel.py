"""V1.5 read-only streaming research workbook. Never approves or sends alerts."""
import csv,gzip,json,os,re,tempfile
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
from urllib.parse import urlsplit
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font,PatternFill
from openpyxl.formatting.rule import FormulaRule
from openpyxl.utils import get_column_letter
from unified_mrl import FIELDS,number,atomic_json,norm
VERSION='1.5.0'
AUTHORITIES=('EU','FSSAI','Codex')
LIMIT=1048575
# Excel limits hyperlinks per sheet; link only compact review sheets, retain URLs everywhere.
def official(url):
    try:
        u=urlsplit(url); h=u.hostname or ''
        return u.scheme=='https' and not u.username and not u.password and any(h==d or h.endswith('.'+d) for d in ('fao.org','who.int','europa.eu','fssai.gov.in','egazette.gov.in'))
    except ValueError: return False

def text(v):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',str(v if v is not None else ''))[:32767]

from rice_scope import rice_category
def rice(r):
    return bool(rice_category(r["commodity"]))

class Sheet:
    def __init__(self,wb,name,fields,links=False):
        self.ws=wb.create_sheet(name); self.fields=list(fields); self.n=0; self.links=links; self.link_count=0
        self.ws.freeze_panes='C2'; self.ws.sheet_view.showGridLines=False
        for i,k in enumerate(fields,1): self.ws.column_dimensions[get_column_letter(i)].width= min(48,max(16,len(k)+3, 38 if any(x in k for x in ('source','evidence','reference','impact','residue','blockers','freshness')) else 22))
        header=[]
        for k in fields:
            c=WriteOnlyCell(self.ws,value=k.replace('_',' ').title()); c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='17364D'); header.append(c)
        self.ws.append(header)
    def add(self,r):
        if self.n>=LIMIT: raise ValueError('Excel row limit exceeded')
        cells=[]
        for k in self.fields:
            v=r.get(k,''); d=number(v) if k in ('mrl','mrl_a','mrl_b') else None
            if d is not None and d.adjusted() in range(-300,301) and len(d.as_tuple().digits)<=15: cells.append(float(d)); continue
            if isinstance(v,(int,float)) and not isinstance(v,bool): cells.append(v); continue
            s=text(v)
            if not s: cells.append(None); continue
            if self.links and self.link_count<65000 and official(s):
                c=WriteOnlyCell(self.ws,value=s); c.data_type='s'; c.hyperlink=s; c.style='Hyperlink'; self.link_count+=1; cells.append(c)
            elif s.startswith('='):
                c=WriteOnlyCell(self.ws,value=s); c.data_type='s'; cells.append(c)
            else: cells.append(s)
        self.ws.append(cells); self.n+=1
    def finish(self):
        self.ws.auto_filter.ref=f'A1:{get_column_letter(len(self.fields))}{self.n+1}'
        if self.n:
            for key in ('review_status','approval_status','freshness','classification','blockers'):
                if key not in self.fields: continue
                col=get_column_letter(self.fields.index(key)+1); area=f'{col}2:{col}{self.n+1}'
                formula=f'LEN({col}2)>0' if key=='blockers' else f'OR(ISNUMBER(SEARCH("pending",{col}2)),ISNUMBER(SEARCH("unconfirmed",{col}2)),ISNUMBER(SEARCH("stricter",{col}2)),ISNUMBER(SEARCH("blocked",{col}2)))'
                self.ws.conditional_formatting.add(area,FormulaRule(formula=[formula],fill=PatternFill('solid',fgColor='FFF0C2')))
        self.ws.close()

def readcsv(p):
    op=gzip.open if p.suffix=='.gz' else open
    with op(p,'rt',encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames): raise ValueError('Invalid CSV header')
        for r in reader:
            if None in r or None in r.values(): raise ValueError('Malformed CSV row')
            yield r

def run(root=Path('.')):
    out=root/'docs/data'; statuspath=out/'excel_status.json'; target=out/'Global_MRL_Master.xlsx'; temp=out/'Global_MRL_Master.tmp.xlsx'
    wb=None; sheets=[]
    try:
        u=json.loads((out/'unified_status.json').read_text()); m=json.loads((out/'mapping_status.json').read_text())
        if u['status']!='Research export; no legal equivalence established' or m['status']!='Research mapping only; no legal equivalence or alerts' or u['counts']!=m['source_counts']: raise ValueError('Upstream status mismatch')
        wb=Workbook(write_only=True)
        def sheet(n,f,links=False):
            s=Sheet(wb,n,f,links); sheets.append(s); return s
        dash=sheet('Dashboard',['metric','value','interpretation']); master=sheet('Master MRL Database',FIELDS); rs=sheet('Rice MRLs',FIELDS,True); counts=Counter(); scopes=Counter()
        for a in AUTHORITIES:
            for r in readcsv(out/f'unified_{a.lower()}.csv.gz'):
                if not set(FIELDS)<=r.keys() or r['authority']!=a: raise ValueError('Invalid master schema or authority')
                counts[a]+=1; scopes[(a,r['scope'])]+=1; master.add(r)
                if rice(r): rs.add(r)
        if dict(counts)!=u['counts']: raise ValueError('Master count mismatch')
        def copy(name,file,expected=None,order=None):
            p=out/file
            with p.open(encoding='utf-8-sig',newline='') as f: fields=next(csv.reader(f))
            if order: fields=[k for k in order if k in fields]+[k for k in fields if k not in order]
            s=sheet(name,fields,True)
            for r in readcsv(p): s.add(r)
            if expected is not None and s.n!=expected: raise ValueError('Count mismatch: '+file)
            return s
        copy('Pesticide Comparison','mapping_review.csv',m['pairs'],['pesticide','commodity','authority_a','authority_b','mrl_a','mrl_b','review_status','blockers'])
        copy('Commodity Comparison','mapping_review.csv',m['pairs'],['commodity','pesticide','authority_a','authority_b','mrl_a','mrl_b','review_status','blockers'])
        copy('Mapping Review','mapping_review.csv',m['pairs'])
        copy('Name Match Review','unified_comparison.csv',u['name_match_groups'])
        copy('Regulatory Changes','unified_history.csv',u['history_rows'])
        copy('Verification Queue','unified_review.csv',u['review_rows'])
        lab=sheet('Laboratory Impact',['authority','record_id','classification','impact','review','evidence'],True)
        for r in readcsv(out/'unified_history.csv'): lab.add(r)
        for r in readcsv(out/'mapping_review.csv'): lab.add(dict(authority=r['authority_a']+' / '+r['authority_b'],record_id=r['mapping_id'],classification='Research mapping',impact=r['impact'],review=r['review_status'],evidence=r['evidence_sha256']))
        copy('FSSAI Approval Template','fssai_approval_template.csv'); copy('Codex Approval Template','codex_approval_template.csv')
        from mrl_mapping import APPROVAL
        ma=sheet('Mapping Approval Template',APPROVAL)
        for r in readcsv(out/'mapping_review.csv'):
            if r['review_status']=='Pending': ma.add({k:r[k] for k in ('mapping_id','evidence_sha256')})
        src=sheet('Source Status',['authority','scope','rows','freshness','checked_at'])
        for (a,s),n in sorted(scopes.items()): src.add(dict(authority=a,scope=s,rows=n,freshness=u['source_status'][a],checked_at=u['checked_at']))
        for metric,value,interpretation in [('Research only','NOT APPROVED','No automatic LIMS updates or alerts'),('Total records',sum(counts.values()),'Includes historical and other variants'),('Rice name-screened records',rs.n,'Includes rice-derived products; no group inheritance'),('Mapping pairs',m['pairs'],'Review only'),('Verification records',u['review_rows'],'Not necessarily all pending'),('History rows',u['history_rows'],'Available upstream history'),('Source observation',u['checked_at'],'Not legal effective date'),('Approval templates','Read only export','Enter decisions in existing inputs CSV ledgers, not this workbook')]+[(a,counts[a],u['source_status'][a]) for a in AUTHORITIES]: dash.add(dict(metric=metric,value=value,interpretation=interpretation))
        for s in sheets: s.finish()
        wb.save(temp)
        if temp.stat().st_size>=95*1024**2: raise ValueError('Workbook exceeds safe GitHub file size; split export required')
        temp.replace(target)
        result=dict(version=VERSION,status='Research workbook generated; no legal approval or alerts',counts=dict(counts),total=sum(counts.values()),rice_rows=rs.n,mapping_pairs=m['pairs'],sheets={s.ws.title:s.n for s in sheets},bytes=target.stat().st_size,checked_at=datetime.now(timezone.utc).isoformat(),alerts_sent=0)
        atomic_json(statuspath,result); return result
    except Exception as e:
        for s in sheets:
            try:
                if not s.ws.closed: s.ws.close()
            except Exception: pass
        temp.unlink(missing_ok=True)
        atomic_json(statuspath,dict(version=VERSION,status='Blocked; previous workbook may be stale',error=str(e),alerts_sent=0)); raise
if __name__=='__main__': print(json.dumps(run(),indent=2))
