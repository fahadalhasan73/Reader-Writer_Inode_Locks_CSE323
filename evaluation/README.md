# CSE323 xv6 reader-writer inode lock evaluation

## Files
- `rwbench.c`: identical user-space benchmark for original and modified xv6.
- `install_benchmark.py`: installs `user/rwbench.c` and adds it to `UPROGS` in the current xv6 `Makefile`.
- `evaluate.py`: parses captured xv6 output and produces a score and CSV.

## Workloads
Each worker independently opens the same file, reads/writes a 256-byte block, and closes it for each operation. A pipe barrier releases workers together. Read-only cases: 1/2/4/8 readers, 4,000 operations per worker. Write-only cases: 1/2/4 writers, 1,200 operations per worker. Mixed cases: 2R1W, 4R2W, 6R2W, 1,800 operations per worker. Each read validates an all-A or all-B block. Results include completed operations, elapsed uptime ticks, errors, and maximum per-write open/write/close duration in ticks.

## Setup (from your xv6 directory)

1. Copy the entire evaluation bundle to a stable directory OUTSIDE your Git repository, e.g. `~/rwlock-evaluation/`.
2. On the modified branch (`feature/rw-inode-lock`):
   ```bash
   python3 ~/rwlock-evaluation/install_benchmark.py
   git add Makefile user/rwbench.c
   git commit -m "test: add branch-neutral filesystem benchmark"
   git rev-parse --short HEAD
   ```
   Record this new benchmark commit SHA as `BENCH_COMMIT`.
3. Build and boot:
   ```bash
   make clean
   make qemu
   ```
   In xv6 run `rwbench` **three times**. Capture full output (see below). Exit QEMU with Ctrl-A, then X.
4. Save modified log as `~/rwlock-evaluation/modified.log`.
5. Create a baseline branch starting from the original xv6 branch (NOT from the reader-writer implementation):
   ```bash
   git switch -c eval-baseline feature/import-xv6
   python3 ~/rwlock-evaluation/install_benchmark.py
   git add Makefile user/rwbench.c
   git commit -m "test: add branch-neutral filesystem benchmark"
   make clean
   make qemu
   ```
   Installing the same source separately avoids cherry-pick conflicts if the two Makefiles differ. The original inode-lock implementation stays untouched. Verify the baseline really uses sleeplocks in `kernel/file.h` and `kernel/fs.c`.
6. In baseline xv6 run `rwbench` three times. Save full output as `~/rwlock-evaluation/baseline.log`.
7. Compare:
   ```bash
   python3 ~/rwlock-evaluation/evaluate.py ~/rwlock-evaluation/baseline.log ~/rwlock-evaluation/modified.log --output ~/rwlock-evaluation/results.csv
   ```
8. Restore modified branch:
   ```bash
   git switch feature/rw-inode-lock
   make clean
   ```

## Capturing console logs
Run from the host xv6 directory:
```bash
script -q -f ~/rwlock-evaluation/modified.log -c 'make qemu'
```
When xv6 shows `$`, type `rwbench` three separate times. Exit QEMU with Ctrl-A then X. `script` exits and saves the terminal transcript. For baseline, use the same command with `baseline.log`.

## Score
Weights: read throughput 30%, write throughput 20%, mixed throughput 35%, writer responsiveness 15%. For each case throughput = successful operations / elapsed seconds, with 100 uptime ticks per second (verify the timer for your xv6 fork). Use the median throughput over the three runs. For each category average the per-case modified/baseline throughput ratios. Responsiveness is the mean ratio `(baseline worst write ticks + 1)/(modified worst write ticks + 1)` across mixed cases, using medians over repetitions. Each criterion score is `min(100, 50 * ratio)`; final score is the weighted sum. Baseline scores 50/100 by definition. No correctness credit is baked into the score: both versions must pass their regression suites independently.

## Scientific limitations
- `uptime()` is a coarse timer; short operations can measure 0 ticks. The +1 tick in responsiveness avoids division by zero but reduces sensitivity.
- This measures end-to-end open/read-or-write/close performance, not isolated inode-lock acquisition time.
- Shared xv6 filesystem logging and metadata operations may serialize workload portions even with reader-writer inode locks.
- Writer responsiveness is a proxy, not proof of starvation freedom.
- Runs should use the same QEMU configuration, CPU count, filesystem size, and host load. Prefer >=3 runs per branch and compare medians.
- Run `usertests` on the baseline separately; the modified version has already passed in the current conversation.
