
#ifndef RWLOCK_H
#define RWLOCK_H

#include "spinlock.h"

// Policy 03: Phase-Alternating Reader-Writer Lock.
//
// Writers are served using FIFO tickets.
// Waiting readers are admitted as a cohort when
// a writer releases the lock.
//
// New readers cannot join an already opened cohort
// while writers are waiting.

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

  // Reader cohort tickets.
  uint next_reader_ticket;
  uint reader_cutoff;
  uint reader_quota;

  // Whether a reader cohort is open.
  int reader_phase;

  char *name;
};

void initrwlock(struct rwlock *lock, char *name);
void acquireread(struct rwlock *lock);
void releaseread(struct rwlock *lock);
void acquirewrite(struct rwlock *lock);
void releasewrite(struct rwlock *lock);
int holdingwrite(struct rwlock *lock);

#endif // RWLOCK_H
