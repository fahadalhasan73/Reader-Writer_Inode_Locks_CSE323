#ifndef RWLOCK_H
#define RWLOCK_H

#include "spinlock.h"

struct rwlock {
  struct spinlock lk;
  int readers;
  int writer;
  int writer_pid;
  int waiting_readers;
  int waiting_writers;
  uint next_writer_ticket;
  uint serving_writer_ticket;
  uint next_reader_ticket;
  uint serving_reader_ticket;
  int reader_cohort_active;
  uint cohort_quota;
  uint cohort_cutoff;
  char *name;
};

void initrwlock(struct rwlock *lock, char *name);
void acquireread(struct rwlock *lock);
void releaseread(struct rwlock *lock);
void acquirewrite(struct rwlock *lock);
void releasewrite(struct rwlock *lock);
int holdingwrite(struct rwlock *lock);

#endif
