#!/usr/bin/env python3
"""Compare xv6 BENCH logs and calculate a transparent relative score."""
import argparse
import csv
import re
import statistics
from pathlib import Path

TICKS_PER_SECOND = 100.0  # Verify for your xv6 timer configuration.
WEIGHTS = {'read': 0.30, 'write': 0.20, 'mixed': 0.35, 'latency': 0.15}
PATTERN = re.compile(r'BENCH,([a-z0-9_]+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+)')


def load(path):
    text = Path(path).read_text(errors='replace')
    if text.count('BENCH_BEGIN') != text.count('BENCH_END') or not text.count('BENCH_END'):
        raise ValueError(f'{path}: incomplete benchmark run(s)')
    records = {}
    for m in PATTERN.finditer(text):
        name, readers, writers, ops, ticks, errors, worst = m.groups()
        readers, writers, ops, ticks, errors, worst = map(int, (readers, writers, ops, ticks, errors, worst))
        if errors or ops <= 0 or ticks <= 0:
            raise ValueError(f'{path}: invalid or failed case {name}: errors={errors}, ops={ops}, ticks={ticks}')
        records.setdefault(name, []).append({
            'readers': readers, 'writers': writers, 'ops': ops,
            'ticks': ticks, 'throughput': ops * TICKS_PER_SECOND / ticks,
            'worst': worst,
        })
    expected = {'read_1', 'read_2', 'read_4', 'read_8', 'write_1', 'write_2', 'write_4',
                'mixed_2r1w', 'mixed_4r2w', 'mixed_6r2w'}
    if set(records) != expected:
        raise ValueError(f'{path}: missing={sorted(expected-set(records))}; extra={sorted(set(records)-expected)}')
    counts = {len(v) for v in records.values()}
    if len(counts) != 1:
        raise ValueError(f'{path}: inconsistent number of repetitions across cases')
    return {name: {
        'throughput': statistics.median(x['throughput'] for x in samples),
        'worst': statistics.median(x['worst'] for x in samples),
        'readers': samples[0]['readers'], 'writers': samples[0]['writers'],
        'runs': len(samples),
    } for name, samples in records.items()}


def average_ratio(names, base, mod):
    return statistics.mean(mod[n]['throughput'] / base[n]['throughput'] for n in names)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('baseline_log')
    ap.add_argument('modified_log')
    ap.add_argument('--output', default='evaluation_results.csv')
    args = ap.parse_args()
    base, mod = load(args.baseline_log), load(args.modified_log)
    if {n: base[n]['runs'] for n in base} != {n: mod[n]['runs'] for n in mod}:
        print('WARNING: baseline and modified have different repetition counts')
    rows = []
    for name in sorted(base):
        b, m = base[name], mod[name]
        rows.append({
            'case': name, 'readers': b['readers'], 'writers': b['writers'],
            'baseline_ops_sec': round(b['throughput'], 2),
            'modified_ops_sec': round(m['throughput'], 2),
            'speedup': round(m['throughput'] / b['throughput'], 4),
            'improvement_pct': round((m['throughput'] / b['throughput'] - 1) * 100, 2),
            'baseline_worst_writer_ticks': b['worst'],
            'modified_worst_writer_ticks': m['worst'],
        })
    with open(args.output, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    read = average_ratio([n for n in base if n.startswith('read_')], base, mod)
    write = average_ratio([n for n in base if n.startswith('write_')], base, mod)
    mixed = average_ratio([n for n in base if n.startswith('mixed_')], base, mod)
    # Coarse uptime clock: add 1 tick to avoid division by zero.
    # Worst writer operation duration is an imperfect responsiveness proxy.
    latency = statistics.mean((base[n]['worst'] + 1) / (mod[n]['worst'] + 1)
                              for n in base if n.startswith('mixed_'))
    ratios = {'read': read, 'write': write, 'mixed': mixed, 'latency': latency}
    score = sum(WEIGHTS[k] * min(100.0, 50.0 * v) for k, v in ratios.items())
    print('EVALUATION RESULTS (original xv6 baseline = 50/100)')
    print('Case                  Baseline ops/s   Modified ops/s    Speedup')
    for r in rows:
        print(f"{r['case']:<22}{r['baseline_ops_sec']:>12.2f}{r['modified_ops_sec']:>17.2f}{r['speedup']:>11.3f}x")
    print('\nCriteria (ratio, weighted contribution):')
    for k, v in ratios.items():
        print(f'  {k:<10} {v:.3f}x   {WEIGHTS[k] * min(100, 50*v):.2f} / {WEIGHTS[k]*100:.0f}')
    print(f'\nMODIFIED PERFORMANCE SCORE: {score:.2f} / 100')
    print('ORIGINAL BASELINE SCORE: 50.00 / 100 (by definition)')
    print('Correctness is a separate mandatory gate; this score does not certify it.')
    print('Writer responsiveness is a coarse proxy, not a starvation-freedom proof.')
    print(f'Per-case results saved to: {args.output}')


if __name__ == '__main__':
    main()
