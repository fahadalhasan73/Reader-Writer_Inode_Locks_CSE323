# Optimization report

Starting target: 58.96

| Policy | Model | Status | Initial score | Confirmation | Final score | Reason |
|---|---|---|---|---|---|---|
| Demand-Scaled Cohort Alternation Lock | gemini-3.6-flash | accepted | 61.53 | 59.69 | 59.69 | Passed configured tests and score threshold |

## Attempt 1: Demand-Scaled Cohort Alternation Lock

**rationale:** Enhances the phase-swapped cohort alternation mechanism by dynamically scaling the maximum consecutive writer burst limit based on waiting reader queue pressure. When reader queue length exceeds a high-pressure threshold, the writer burst limit is dynamically reduced from 2 to 1 turn to guarantee rapid reader cohort admission under heavy mixed contention, while preserving writer throughput when reader contention is light.

**algorithm_family:** Demand-Scaled Phase-Swapped Cohort Alternation

**functional_changes:** Dynamically scales the maximum consecutive writer burst limit between 1 and 2 based on the count of waiting readers during writer releases. When waiting readers exceed a pressure limit of 4, the writer burst limit scales down to 1 to reduce reader queuing delay.

**optimization_targets:** Mixed workload reader latency, queue turnaround time under heavy reader-writer contention, and starvation prevention.

**expected_improvements:** Reduces worst-case reader wait time during multi-writer contention without sacrificing writer throughput under normal contention levels.

**correctness_argument:** Mutual exclusion is guaranteed because writers verify both zero active readers and an inactive reader phase before proceeding. Reader cohorts snapshot ticket counters upon phase opening, preventing unbounded barging while guaranteeing bounded progress.

**potential_tradeoffs:** Dynamic boundary calculation introduces slight evaluation overhead during writer release under contention.

### Initial evaluation
| Criterion | Ratio | Points | Maximum |
|---|---|---|---|
| read | 0.943 | 14.14 | 30 |
| write | 1.641 | 16.41 | 20 |
| mixed | 1.140 | 19.94 | 35 |
| latency | 1.472 | 11.04 | 15 |

| Workload | Speedup | Change % | Worst writer ticks |
|---|---|---|---|
| mixed_2r1w | 1.2775 | 27.75 | 11 |
| mixed_4r2w | 0.987 | -1.3 | 70 |
| mixed_6r2w | 1.1542 | 15.42 | 224 |
| read_1 | 0.9623 | -3.77 | 0 |
| read_2 | 0.9395 | -6.05 | 0 |
| read_4 | 0.9456 | -5.44 | 0 |
| read_8 | 0.9232 | -7.68 | 0 |
| write_1 | 1.8018 | 80.18 | 1 |
| write_2 | 2.0 | 100.0 | 2 |
| write_4 | 1.1203 | 12.03 | 37 |

### Confirmation evaluation
| Criterion | Ratio | Points | Maximum |
|---|---|---|---|
| read | 0.931 | 13.97 | 30 |
| write | 1.504 | 15.04 | 20 |
| mixed | 1.083 | 18.95 | 35 |
| latency | 1.564 | 11.73 | 15 |

| Workload | Speedup | Change % | Worst writer ticks |
|---|---|---|---|
| mixed_2r1w | 1.3234 | 32.34 | 13 |
| mixed_4r2w | 0.9102 | -8.98 | 80 |
| mixed_6r2w | 1.0153 | 1.53 | 115 |
| read_1 | 0.9444 | -5.56 | 0 |
| read_2 | 0.9309 | -6.91 | 0 |
| read_4 | 0.9346 | -6.54 | 0 |
| read_8 | 0.9156 | -8.44 | 0 |
| write_1 | 1.7544 | 75.44 | 1 |
| write_2 | 1.7619 | 76.19 | 5 |
| write_4 | 0.9944 | -0.56 | 29 |

Model rationale is not a correctness proof. Normalized fingerprints are not semantic equivalence proofs. Confirmation against a historical threshold is not a controlled statistical comparison. Review code before promotion.
