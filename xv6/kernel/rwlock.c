
#include "types.h"
#include "riscv.h"
#include "rwlock.h"

#include "defs.h"
#include "param.h"
#include "proc.h"

// Caller holds lock->lk.
static void
checkrwlock(struct rwlock *lock)
{
  if (lock->readers < 0)
    panic("rwlock: negative readers");

  if (lock->writer != 0 && lock->writer != 1)
    panic("rwlock: invalid writer");

  if (lock->writer && lock->readers != 0)
    panic("rwlock: overlap");

  if (lock->waiting_readers < 0 ||
      lock->waiting_writers < 0)
    panic("rwlock: negative waiters");

  if (lock->writer && lock->writer_pid <= 0)
    panic("rwlock: invalid owner");

  if (!lock->writer && lock->writer_pid != 0)
    panic("rwlock: stale owner");

  // FIFO writer accounting.
  if ((uint)lock->waiting_writers +
      (uint)lock->writer !=
      lock->next_ticket - lock->serving_ticket)
    panic("rwlock: writer tickets");

  if (lock->reader_phase != 0 &&
      lock->reader_phase != 1)
    panic("rwlock: invalid phase");

  if (!lock->reader_phase &&
      lock->reader_quota != 0)
    panic("rwlock: inactive quota");

  if (lock->reader_phase &&
      lock->reader_quota == 0)
    panic("rwlock: empty phase");

  if (lock->reader_quota >
      (uint)lock->waiting_readers)
    panic("rwlock: invalid quota");

  if (lock->reader_phase && lock->writer)
    panic("rwlock: phase overlap");

  if (lock->writer_streak > RW_WRITER_BURST_MAX)
    panic("rwlock: writer streak");
}

// Caller holds lock->lk.
static void
close_reader_phase(struct rwlock *lock)
{
  lock->reader_phase = 0;
  lock->reader_quota = 0;
}

// Caller holds lock->lk.
static void
open_reader_phase(struct rwlock *lock)
{
  if (lock->waiting_readers == 0) {
    close_reader_phase(lock);
    return;
  }

  // Snapshot the readers already waiting.
  // Readers arriving later cannot join this cohort.
  lock->reader_cutoff = lock->next_reader_ticket;
  lock->reader_quota = (uint)lock->waiting_readers;
  lock->reader_phase = 1;

  // A reader turn resets the writer burst.
  lock->writer_streak = 0;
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

  lock->next_ticket = 0;
  lock->serving_ticket = 0;

  lock->next_reader_ticket = 0;
  lock->reader_cutoff = 0;
  lock->reader_quota = 0;
  lock->reader_phase = 0;

  lock->writer_streak = 0;

  lock->name = name;
}

void
acquireread(struct rwlock *lock)
{
  acquire(&lock->lk);

  // Fast path: uncontended shared access.
  if (!lock->writer &&
      lock->waiting_writers == 0 &&
      lock->waiting_readers == 0 &&
      !lock->reader_phase) {

    lock->readers++;
    lock->writer_streak = 0;

    checkrwlock(lock);
    release(&lock->lk);
    return;
  }

  // Join the waiting-reader queue.
  uint my_ticket = lock->next_reader_ticket++;
  lock->waiting_readers++;

  checkrwlock(lock);

  for (;;) {
    // Signed modular comparison is valid provided
    // fewer than 2^31 reader tickets are outstanding.
    int in_phase =
        lock->reader_phase &&
        (int)(my_ticket - lock->reader_cutoff) < 0;

    int normal_admission =
        !lock->writer &&
        lock->waiting_writers == 0 &&
        !lock->reader_phase;

    if (!lock->writer &&
        (in_phase || normal_admission)) {

      lock->waiting_readers--;
      lock->readers++;

      if (in_phase) {
        if (lock->reader_quota == 0)
          panic("rwlock: phase quota");

        lock->reader_quota--;

        if (lock->reader_quota == 0)
          close_reader_phase(lock);
      } else {
        lock->writer_streak = 0;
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

  checkrwlock(lock);

  // The final reader may release a waiting writer.
  if (lock->readers == 0)
    wakeup(lock);

  release(&lock->lk);
}

void
acquirewrite(struct rwlock *lock)
{
  acquire(&lock->lk);

  // FIFO writer ticket.
  uint my_ticket = lock->next_ticket++;
  lock->waiting_writers++;

  checkrwlock(lock);

  while (lock->writer ||
         lock->readers > 0 ||
         lock->reader_phase ||
         my_ticket != lock->serving_ticket) {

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

  if (!lock->writer ||
      lock->writer_pid != myproc()->pid)
    panic("releasewrite");

  lock->writer = 0;
  lock->writer_pid = 0;

  lock->serving_ticket++;

  // Count consecutive writers during contention.
  if (lock->writer_streak < RW_WRITER_BURST_MAX)
    lock->writer_streak++;

  if (lock->waiting_readers > 0 &&
      (lock->waiting_writers == 0 ||
       lock->writer_streak >= RW_WRITER_BURST_MAX)) {

    // Readers receive a cohort turn.
    open_reader_phase(lock);

  } else {
    // Continue FIFO writer scheduling.
    close_reader_phase(lock);

    if (lock->waiting_readers == 0)
      lock->writer_streak = 0;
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

  r = lock->writer &&
      lock->writer_pid == myproc()->pid;

  release(&lock->lk);
  return r;
}
