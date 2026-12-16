def report(out,best,records):
    lines=['# Optimization report','',f'Starting target: {best["score"]}','', '| Policy | Model | Status | Score | Reason |','|---|---|---|---|---|']
    for r in records:
        lines.append('| '+' | '.join(str(r.get(k,'')).replace('|','/').replace('\n',' ') for k in ('name','model','status','score','reason'))+' |')
    for r in records:
        if r['status']=='accepted': lines.extend(['','## Accepted policy rationale',r['rationale']])
    lines.extend(['','Model rationale is not a correctness proof. Reproduce scores and review code before promotion.'])
    (out/'report.md').write_text('\n'.join(lines)+'\n')
