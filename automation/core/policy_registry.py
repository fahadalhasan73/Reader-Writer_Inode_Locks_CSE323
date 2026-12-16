import json, csv, hashlib, os
from decimal import Decimal
from pathlib import Path

def save(path, obj):
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False)+'\n')
    os.replace(tmp,path)

def digest(c):
    return hashlib.sha256(json.dumps([c['rwlock_c'],c['rwlock_h']],ensure_ascii=False).encode()).hexdigest()

def history(root):
    records=[]
    for p in sorted((root/'automation/runs').glob('*/attempt-*/feedback.json')):
        r=json.loads(p.read_text()); r['archive_path']=str(p.parent.relative_to(root)); records.append(r)
    return records

def refresh(root):
    manual=list(csv.DictReader((root/'evaluation/summary.csv').read_text().splitlines()))
    records=history(root)
    best=max(manual,key=lambda r:Decimal(r['total_score']))
    winner={'source':'manual','score':best['total_score'],'branch':best['branch'],'name':best['policy_name']}
    for r in records:
        if r.get('status')=='accepted' and Decimal(r['score'])>Decimal(winner['score']):
            winner={'source':'ai','score':r['score'],'archive_path':r['archive_path'],'name':r['name']}
    reg=root/'automation/registry'; reg.mkdir(exist_ok=True)
    save(reg/'policies.json',{'manual':manual,'automated':records}); save(reg/'best_policy.json',winner)
    tmp=reg/'leaderboard.csv.tmp'
    with tmp.open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['name','score','status','source'])
        for r in manual: w.writerow([r['policy_name'],r['total_score'],'manual',r['branch']])
        for r in records: w.writerow([r.get('name','unknown'),r.get('score',''),r['status'],r['archive_path']])
    os.replace(tmp,reg/'leaderboard.csv')
    return winner,records
