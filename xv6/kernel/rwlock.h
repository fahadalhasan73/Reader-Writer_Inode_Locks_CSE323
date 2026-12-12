
#ifndef RWLOCK_H
#define RWLOCK_H

#include "spinlock.h"

// Policy 02: Bounded Reader-Writer Batching.
//
// Writers use FIFO tickets.
// Waiting readers use FIFO tickets.
// A reader batch admits at most RW_READER_BATCH_MAX
// waiting readers between successive writers.

struct rwlock {
  struct spinlock lk;

  // Active ownership.
  int readers;
  int writer;
  int writer_pid;

  // Waiting processes.
  int waiting_readers;
  int waiting_writers;

  // FIFO writer tickets.
  uint next_ticket;
  uint serving_ticket;

  // FIFO waiting-reader tickets.
  uint next_reader_ticket;
  uint serving_reader_ticket;

  // Bounded reader batch.
  int reader_phase;
  uint reader_quota;

  char *name;
};

void initrwlock(struct rwlock *lock, char *name);
void acquireread(struct rwlock *lock);
void releaseread(struct rwlock *lock);
void acquirewrite(struct rwlock *lock);
void releasewrite(struct rwlock *lock);
int holdingwrite(struct rwlock *lock);

#endif // RWLOCK_H
