# Optimization report

Starting target: 53.11

| Policy | Model | Status | Initial score | Confirmation | Final score | Reason |
|---|---|---|---|---|---|---|
| Phase-Swapped Cohort Alternation Lock | gemini-3.6-flash | accepted | 58.96 | 62.45 | 58.96 | Passed configured tests and score threshold |

## Attempt 1: Phase-Swapped Cohort Alternation Lock

**rationale:** Introduces a phase-swapped cohort alternation policy with a maximum writer burst limit of 3 consecutive writes during reader contention. Readers arriving before a cohort cutoff snapshot are admitted concurrently when a reader phase is opened upon writer release, while writers are dispatched via a FIFO ticket queue. This design balances reader throughput and writer latency without allowing writer or reader starvation.

**algorithm_family:** Phase-Swapped Cohort Alternation with Max Writer Limit

**functional_changes:** Combines a strict 3-writer consecutive execution limit under reader contention with ticket snapshot cohort admission for waiting readers, transitioning between writer servicing and reader cohort phases.

**optimization_targets:** Mixed reader-writer workload throughput, writer latency bounds, and reader starvation prevention.

**expected_improvements:** Improves overall system throughput under mixed file system operations by avoiding reader starvation without inducing write latency spikes.

**correctness_argument:** Mutual exclusion is preserved since writers check both active readers count and active_phase state before entering, while reader phases strictly open only when no writer holds the lock.

**potential_tradeoffs:** Under heavy continuous writer contention, readers may wait for up to 3 consecutive writer turns before gaining shared access.

### Initial evaluation
| Criterion | Ratio | Points | Maximum |
|---|---|---|---|
| read | 0.934 | 14.01 | 30 |
| write | 1.557 | 15.57 | 20 |
| mixed | 1.167 | 20.43 | 35 |
| latency | 1.194 | 8.95 | 15 |

| Workload | Speedup | Change % | Worst writer ticks |
|---|---|---|---|
| mixed_2r1w | 1.4167 | 41.67 | 11 |
| mixed_4r2w | 0.9806 | -1.94 | 141 |
| mixed_6r2w | 1.1048 | 10.48 | 191 |
| read_1 | 0.9444 | -5.56 | 0 |
| read_2 | 0.9352 | -6.48 | 0 |
| read_4 | 0.9412 | -5.88 | 0 |
| read_8 | 0.9145 | -8.55 | 0 |
| write_1 | 1.8018 | 80.18 | 1 |
| write_2 | 1.9221 | 92.21 | 3 |
| write_4 | 0.9465 | -5.35 | 34 |

### Confirmation evaluation
| Criterion | Ratio | Points | Maximum |
|---|---|---|---|
| read | 0.937 | 14.06 | 30 |
| write | 1.589 | 15.89 | 20 |
| mixed | 1.155 | 20.21 | 35 |
| latency | 1.639 | 12.29 | 15 |

| Workload | Speedup | Change % | Worst writer ticks |
|---|---|---|---|
| mixed_2r1w | 1.4258 | 42.58 | 8 |
| mixed_4r2w | 0.9712 | -2.88 | 74 |
| mixed_6r2w | 1.0667 | 6.67 | 211 |
| read_1 | 0.9533 | -4.67 | 0 |
| read_2 | 0.9352 | -6.48 | 0 |
| read_4 | 0.9434 | -5.66 | 0 |
| read_8 | 0.9177 | -8.23 | 0 |
| write_1 | 1.7857 | 78.57 | 1 |
| write_2 | 1.9474 | 94.74 | 3 |
| write_4 | 1.0351 | 3.51 | 37 |

Model rationale is not a correctness proof. Normalized fingerprints are not semantic equivalence proofs. Confirmation against a historical threshold is not a controlled statistical comparison. Review code before promotion.
