
#ifndef RWLOCK_H
#define RWLOCK_H

#include "spinlock.h"

// Policy 04: Adaptive Writer-Aware Scheduling.
//
// FIFO writer ordering.
// Reader cohorts are admitted periodically.
// At most RW_WRITER_BURST_MAX consecutive writers
// run while readers are waiting.
//
// Reader tickets identify cohort membership;
// they do not serialize admission.

#define RW_WRITER_BURST_MAX 2

struct rwlock {
  struct spinlock lk;

  // Active ownership.
  int readers;
  int writer;
  int writer_pid;

  // Waiting processes.
  int waiting_readers;
  int waiting_writers;

  // FIFO writer queue.
  uint next_ticket;
  uint serving_ticket;

  // Reader cohort membership.
  uint next_reader_ticket;
  uint reader_cutoff;
  uint reader_quota;
  int reader_phase;

  // Adaptive scheduling state.
  uint writer_streak;

  char *name;
};

void initrwlock(struct rwlock *lock, char *name);
void acquireread(struct rwlock *lock);
void releaseread(struct rwlock *lock);
void acquirewrite(struct rwlock *lock);
void releasewrite(struct rwlock *lock);
int holdingwrite(struct rwlock *lock);

#endif
