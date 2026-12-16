def report(out,best,records):
    def clean(v): return str(v).replace('|','/').replace('\n',' ')
    lines=['# Optimization report','',f'Starting target: {best["score"]}','','| Policy | Model | Status | Initial score | Confirmation | Final score | Reason |','|---|---|---|---|---|---|---|']
    for r in records: lines.append('| '+' | '.join(clean(r.get(k,'')) for k in ('name','model','status','initial_score','confirmation_score','score','reason'))+' |')
    for r in records:
        lines.extend(['',f'## Attempt {r.get("iteration")}: {r["name"]}'])
        for k in ('rationale','algorithm_family','functional_changes','optimization_targets','expected_improvements','correctness_argument','potential_tradeoffs','equivalent_to'):
            if r.get(k): lines.extend(['',f'**{k}:** {r[k]}'])
        for label,key in [('Initial','performance'),('Confirmation','confirmation_performance')]:
            data=r.get(key,{})
            if data:
                lines.extend(['',f'### {label} evaluation','| Criterion | Ratio | Points | Maximum |','|---|---|---|---|'])
                for k,v in data['criteria'].items(): lines.append(f'| {k} | {v["ratio"]} | {v["points"]} | {v["maximum"]} |')
                lines.extend(['','| Workload | Speedup | Change % | Worst writer ticks |','|---|---|---|---|'])
                for v in data['cases']: lines.append('| '+' | '.join(clean(v.get(k,'')) for k in ('case','speedup','improvement_pct','modified_worst_writer_ticks'))+' |')
    lines.extend(['','Model rationale is not a correctness proof. Normalized fingerprints are not semantic equivalence proofs. Confirmation against a historical threshold is not a controlled statistical comparison. Review code before promotion.'])
    (out/'report.md').write_text('\n'.join(lines)+'\n')
