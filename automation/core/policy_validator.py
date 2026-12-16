import json,re,sys,time,csv
from decimal import Decimal
from pathlib import Path
from .benchmark_runner import run,qemu
EXPECTED_CASES={k:(r,w,(r+w)*n) for k,r,w,n in [('read_1',1,0,4000),('read_2',2,0,4000),('read_4',4,0,4000),('read_8',8,0,4000),('write_1',0,1,1200),('write_2',0,2,1200),('write_4',0,4,1200),('mixed_2r1w',2,1,1800),('mixed_4r2w',4,2,1800),('mixed_6r2w',6,2,1800)]}
EXPECTED_OPERATIONS=sum(v[2] for v in EXPECTED_CASES.values())
BENCH_PATTERN=re.compile(r'^BENCH,([a-z0-9_]+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+)$')
SCORE_PATTERN=re.compile(r'^MODIFIED PERFORMANCE SCORE:\s*(\d+(?:\.\d+)?)\s*/\s*100\s*$',re.M)
class PolicyValidationError(RuntimeError): pass
class BuildValidationError(PolicyValidationError): pass
class BenchmarkValidationError(PolicyValidationError): pass
class ScoreValidationError(PolicyValidationError): pass
def normalize_benchmark_line(line): return line.strip().lstrip('\x1b').strip()
def validate_benchmark_log(log_path,expected_runs):
    if expected_runs<1: raise BenchmarkValidationError('Invalid run count')
    runs=[]; current=None
    for raw in Path(log_path).read_text(errors='replace').splitlines():
        line=normalize_benchmark_line(raw)
        if line=='BENCH_BEGIN':
            if current is not None: raise BenchmarkValidationError('Nested benchmark')
            current={}
        elif line=='BENCH_END':
            if current is None or set(current)!=set(EXPECTED_CASES): raise BenchmarkValidationError('Incomplete benchmark')
            runs.append({'run':len(runs)+1,'case_count':len(current),'total_operations':EXPECTED_OPERATIONS,'cases':current}); current=None
        elif line.startswith('BENCH,'):
            m=BENCH_PATTERN.fullmatch(line)
            if not m or current is None: raise BenchmarkValidationError('Malformed or out-of-block record')
            k=m[1]; r,w,ops,ticks,errors,worst=map(int,m.groups()[1:])
            if k in current or EXPECTED_CASES.get(k)!=(r,w,ops) or ticks<=0 or errors or (not w and worst): raise BenchmarkValidationError('Invalid case: '+k)
            current[k]={'readers':r,'writers':w,'operations':ops,'ticks':ticks,'errors':errors,'worst_writer_ticks':worst}
    if current is not None or len(runs)!=expected_runs: raise BenchmarkValidationError('Wrong benchmark repetition count')
    return {'status':'passed','expected_runs':expected_runs,'completed_runs':len(runs),'cases_per_run':len(EXPECTED_CASES),'operations_per_run':EXPECTED_OPERATIONS,'total_operations':EXPECTED_OPERATIONS*len(runs),'total_errors':0,'runs':runs}
def extract_score(output):
    matches=SCORE_PATTERN.findall(output)
    if len(matches)!=1: raise ScoreValidationError('Missing or ambiguous score')
    score=Decimal(matches[0])
    if not score.is_finite() or not 0<=score<=100: raise ScoreValidationError('Invalid score')
    return score
def performance(directory):
    text=(directory/'evaluation.txt').read_text(); criteria={}
    for k,ratio,points,maximum in re.findall(r'^\s*(read|write|mixed|latency)\s+([\d.]+)x\s+([\d.]+)\s*/\s*(\d+)',text,re.M): criteria[k]={'ratio':ratio,'points':points,'maximum':maximum}
    with (directory/'results.csv').open() as f: cases=list(csv.DictReader(f))
    return {'criteria':criteria,'cases':cases}
def evaluate(root,work,d,tests,runs,timeout):
    root,work,d=map(lambda x:Path(x).resolve(),(root,work,d)); d.mkdir(parents=True,exist_ok=True); xv6=work/'xv6'; start=time.monotonic(); report={'status':'running','stage':'initialization'}
    def command(args,name,cwd=xv6):
        result=run(args,cwd,timeout); (d/name).write_text(result.stdout)
        if result.returncode: raise BuildValidationError('Command failed: '+name)
        return result.stdout
    try:
        baseline=root/'evaluation/benchmarks/baseline.log'; validate_benchmark_log(baseline,runs)
        report['stage']='build'; print('[STAGE 01] Building candidate',flush=True)
        for args,name in [(['make','clean'],'clean.log'),(['make','-j2'],'build.log'),(['make','fs.img'],'filesystem-build.log')]: command(args,name)
        report['build']={'status':'passed'}; report['stage']='correctness'; print('[STAGE 02] Running correctness tests',flush=True)
        if not tests: raise PolicyValidationError('No correctness tests')
        qemu(xv6,d/'correctness.log',tests,timeout); report['correctness']={'status':'passed','tests':[t[0] for t in tests]}
        report['stage']='benchmark_preparation'; print('[STAGE 03] Preparing benchmark image',flush=True)
        (xv6/'fs.img').unlink(missing_ok=True); command(['make','fs.img'],'benchmark-image.log')
        report['stage']='benchmark'; print(f'[STAGE 04] Running {runs} benchmark repetitions',flush=True)
        qemu(xv6,d/'benchmark.log',[('rwbench',r'^BENCH_END\s*$')]*runs,timeout); report['benchmark']=validate_benchmark_log(d/'benchmark.log',runs)
        report['stage']='evaluation'; print('[STAGE 05] Calculating performance score',flush=True)
        text=command([sys.executable,str(root/'evaluation/evaluate.py'),str(baseline),str(d/'benchmark.log'),'--output',str(d/'results.csv')],'evaluation.txt',work)
        score=extract_score(text)
        if not (d/'results.csv').stat().st_size: raise ScoreValidationError('Empty results')
        report['evaluation']={'status':'passed','score':str(score),'baseline_runs':runs,'results_file':str(d/'results.csv')}; report.update(status='passed',stage='completed'); print(f'[PASS] PERFORMANCE SCORE: {score} / 100',flush=True); return score
    except BaseException as e:
        report.update(status='failed',failure={'stage':report['stage'],'type':type(e).__name__,'reason':str(e)}); raise
    finally:
        report['duration_seconds']=round(time.monotonic()-start,2); (d/'validation.json').write_text(json.dumps(report,indent=2))
