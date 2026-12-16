"""Offline checks; no API calls, compilation, or QEMU."""
import json
from pathlib import Path
from core.source_analyzer import normalized_digest,index_sources,source_from_archive
from core.context_builder import manual_sources,build
from core.policy_registry import history
from core.policy_validator import validate_benchmark_log,extract_score
ROOT=Path(__file__).resolve().parents[1]
def pair(s,h=''): return {'rwlock_c':s,'rwlock_h':h}
def fp(s): return normalized_digest(pair(s))
assert fp('// comment\nint x=1;')==fp('int x = 1 ;')
assert fp('int x=1;')!=fp('int x=2;')
assert fp('char *s="//";')!=fp('char *s="";')
assert fp('#define F(x) x\n')!=fp('#define F (x) x\n')
assert fp('a + + b;')!=fp('a ++ b;')
print('[PASS] Lexical fingerprint fixtures')
manual=manual_sources(ROOT); records=history(ROOT)
assert len(set(map(normalized_digest,manual.values())))==4
first=next(r for r in records if r['run_id']=='20261216-130421-16a665c0')
assert first['score']=='52.82' and first['functional_novelty'] is False
assert first['equivalent_to']=='policy/04-adaptive-writer-aware'
assert index_sources(ROOT,manual,records)[normalized_digest(source_from_archive(ROOT,first))]=='policy/04-adaptive-writer-aware'
print('[PASS] First AI candidate recognized as Policy 04 duplicate')
for log in sorted((ROOT/'evaluation/benchmarks').glob('*.log')):
    result=validate_benchmark_log(log,3); print('[PASS]',log.name,result['total_operations'])
d=ROOT/first['archive_path']; assert extract_score((d/'evaluation.txt').read_text())==__import__('decimal').Decimal('52.82')
validate_benchmark_log(d/'benchmark.log',3)
best={'source':'manual','branch':'policy/04-adaptive-writer-aware','score':'53.11','name':'Adaptive Writer-Aware Scheduling'}
context=json.loads(build(ROOT,manual,best,records).split('\n',1)[1]); assert any(r['equivalent_to']==best['branch'] for r in context['history'])
print('[PASS] Duplicate annotation included in next prompt')
print('Gemini API calls: 0; QEMU sessions: 0')
