import json,csv,hashlib,os
from decimal import Decimal
from .source_analyzer import normalized_digest,source_from_archive

def save(path,obj):
    tmp=path.with_suffix(path.suffix+'.tmp'); tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n'); os.replace(tmp,path)
def digest(c):
    return hashlib.sha256(json.dumps([c['rwlock_c'],c['rwlock_h']],ensure_ascii=False).encode()).hexdigest()
def history(root):
    from .context_builder import manual_sources
    manual={normalized_digest(c):b for b,c in manual_sources(root).items()}
    records=[]
    for p in sorted((root/'automation/runs').glob('*/attempt-*/feedback.json')):
        r=json.loads(p.read_text()); r['archive_path']=str(p.parent.relative_to(root))
        try:
            fp=normalized_digest(source_from_archive(root,r)); r['normalized_hash']=fp
            if fp in manual: r['functional_novelty']=False; r['equivalent_to']=manual[fp]
        except FileNotFoundError: pass
        records.append(r)
    return records

def refresh(root):
    manual=list(csv.DictReader((root/'evaluation/summary.csv').read_text().splitlines())); records=history(root)
    best=max(manual,key=lambda r:Decimal(r['total_score']))
    winner={'source':'manual','score':best['total_score'],'branch':best['branch'],'name':best['policy_name']}
    for r in records:
        if r.get('status')=='accepted' and r.get('functional_novelty') is not False and Decimal(r['score'])>Decimal(winner['score']):
            winner={'source':'ai','score':r['score'],'archive_path':r['archive_path'],'name':r['name']}
    reg=root/'automation/registry'; reg.mkdir(parents=True,exist_ok=True)
    save(reg/'policies.json',{'manual':manual,'automated':records}); save(reg/'best_policy.json',winner)
    rows=[[r['policy_name'],r['total_score'],'manual',r['branch']] for r in manual]+[[r.get('name','unknown'),r.get('score',''),r['status'],r['archive_path']] for r in records]
    rows.sort(key=lambda r:Decimal(r[1]) if r[1] else Decimal('-Infinity'),reverse=True)
    tmp=reg/'leaderboard.csv.tmp'
    with tmp.open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['name','score','status','source']); w.writerows(rows)
    os.replace(tmp,reg/'leaderboard.csv'); return winner,records
