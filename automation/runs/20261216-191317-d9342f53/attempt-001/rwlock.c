#include "types.h"
#include "riscv.h"
#include "rwlock.h"

#include "defs.h"
#include "param.h"
#include "proc.h"

static void
checkrwlock(struct rwlock *lock)
{
  if (lock->readers < 0)
    panic("rwlock: negative readers");

  if (lock->writer != 0 && lock->writer != 1)
    panic("rwlock: invalid writer");

  if (lock->writer && lock->readers != 0)
    panic("rwlock: overlap");

  if (lock->waiting_readers < 0 || lock->waiting_writers < 0)
    panic("rwlock: negative waiters");

  if (lock->writer && lock->writer_pid <= 0)
    panic("rwlock: invalid owner");

  if (!lock->writer && lock->writer_pid != 0)
    panic("rwlock: stale owner");

  if ((uint)lock->waiting_writers + (uint)lock->writer !=
      lock->next_writer_ticket - lock->serving_writer_ticket)
    panic("rwlock: writer ticket count mismatch");

  if (lock->active_phase != 0 && lock->active_phase != 1)
    panic("rwlock: invalid active_phase");

  if (lock->active_phase && lock->writer)
    panic("rwlock: writer during reader phase");

  if (lock->consecutive_writers < 0)
    panic("rwlock: invalid consecutive_writers");
}

void
initrwlock(struct rwlock *lock, char *name)
{
  initlock(&lock->lk, "rwlock");

  lock->readers = 0;
  lock->writer = 0;
  lock->writer_pid = 0;
  lock->waiting_readers = 0;
  lock->waiting_writers = 0;

  lock->next_writer_ticket = 0;
  lock->serving_writer_ticket = 0;
  lock->next_reader_ticket = 0;
  lock->reader_cutoff = 0;

  lock->active_phase = 0;
  lock->consecutive_writers = 0;
  lock->name = name;
}

void
acquireread(struct rwlock *lock)
{
  acquire(&lock->lk);

  if (!lock->writer && lock->waiting_writers == 0 && lock->waiting_readers == 0 && !lock->active_phase) {
    lock->readers++;
    lock->consecutive_writers = 0;
    checkrwlock(lock);
    release(&lock->lk);
    return;
  }

  uint my_ticket = lock->next_reader_ticket++;
  lock->waiting_readers++;

  checkrwlock(lock);

  for (;;) {
    int in_cohort = lock->active_phase && ((int)(my_ticket - lock->reader_cutoff) < 0);
    int normal_admit = !lock->writer && lock->waiting_writers == 0 && !lock->active_phase;

    if (!lock->writer && (in_cohort || normal_admit)) {
      lock->waiting_readers--;
      lock->readers++;
      if (!lock->active_phase) {
        lock->consecutive_writers = 0;
      }
      checkrwlock(lock);
      release(&lock->lk);
      return;
    }

    sleep_prepare(lock);
    release(&lock->lk);
    sleep();
    acquire(&lock->lk);
  }
}

void
releaseread(struct rwlock *lock)
{
  acquire(&lock->lk);

  if (lock->readers < 1)
    panic("releaseread");

  lock->readers--;

  if (lock->readers == 0) {
    lock->active_phase = 0;
    wakeup(lock);
  }

  checkrwlock(lock);
  release(&lock->lk);
}

void
acquirewrite(struct rwlock *lock)
{
  acquire(&lock->lk);

  uint my_ticket = lock->next_writer_ticket++;
  lock->waiting_writers++;

  checkrwlock(lock);

  while (lock->writer || lock->readers > 0 || lock->active_phase || my_ticket != lock->serving_writer_ticket) {
    sleep_prepare(lock);
    release(&lock->lk);
    sleep();
    acquire(&lock->lk);
  }

  if (lock->writer || lock->readers != 0)
    panic("rwlock: writer overlap");

  lock->waiting_writers--;
  lock->writer = 1;
  lock->writer_pid = myproc()->pid;

  checkrwlock(lock);
  release(&lock->lk);
}

void
releasewrite(struct rwlock *lock)
{
  acquire(&lock->lk);

  if (!lock->writer || lock->writer_pid != myproc()->pid)
    panic("releasewrite");

  lock->writer = 0;
  lock->writer_pid = 0;
  lock->serving_writer_ticket++;

  lock->consecutive_writers++;

  int limit = 2;
  if (lock->waiting_readers > 4) {
    limit = 1;
  } else if (lock->waiting_readers > 0) {
    limit = 2;
  }

  if (lock->waiting_readers > 0 && (lock->waiting_writers == 0 || lock->consecutive_writers >= limit)) {
    lock->active_phase = 1;
    lock->reader_cutoff = lock->next_reader_ticket;
    lock->consecutive_writers = 0;
  } else {
    lock->active_phase = 0;
    if (lock->waiting_readers == 0)
      lock->consecutive_writers = 0;
  }

  checkrwlock(lock);
  wakeup(lock);
  release(&lock->lk);
}

int
holdingwrite(struct rwlock *lock)
{
  int r;

  acquire(&lock->lk);
  r = lock->writer && (lock->writer_pid == myproc()->pid);
  release(&lock->lk);

  return r;
}
