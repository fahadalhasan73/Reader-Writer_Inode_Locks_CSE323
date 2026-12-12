
#include "types.h"
#include "riscv.h"
#include "rwlock.h"

#include "defs.h"
#include "param.h"
#include "proc.h"

#define RW_READER_BATCH_MAX 8

// Verify lock invariants.
// Caller must hold lock->lk.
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

  // Writer ticket accounting.
  if ((uint)lock->waiting_writers +
      (uint)lock->writer !=
      lock->next_ticket - lock->serving_ticket)
    panic("rwlock: writer tickets");

  // Waiting-reader ticket accounting.
  if ((uint)lock->waiting_readers !=
      lock->next_reader_ticket -
      lock->serving_reader_ticket)
    panic("rwlock: reader tickets");

  if (lock->reader_phase != 0 &&
      lock->reader_phase != 1)
    panic("rwlock: invalid phase");

  if (lock->reader_quota > RW_READER_BATCH_MAX)
    panic("rwlock: invalid quota");

  if (!lock->reader_phase &&
      lock->reader_quota != 0)
    panic("rwlock: inactive quota");

  if (lock->reader_phase &&
      lock->reader_quota == 0)
    panic("rwlock: empty phase");

  if (lock->reader_phase &&
      lock->waiting_readers <
      (int)lock->reader_quota)
    panic("rwlock: quota exceeds waiters");

  if (lock->reader_phase && lock->writer)
    panic("rwlock: writer during phase");
}

// Close the current reader batch.
// Caller holds lock->lk.
static void
close_reader_phase(struct rwlock *lock)
{
  lock->reader_phase = 0;
  lock->reader_quota = 0;
}

// Open a bounded batch of waiting readers.
// Caller holds lock->lk.
static void
open_reader_phase(struct rwlock *lock)
{
  if (lock->waiting_readers == 0) {
    close_reader_phase(lock);
    return;
  }

  lock->reader_phase = 1;

  lock->reader_quota =
      (uint)lock->waiting_readers;

  if (lock->reader_quota > RW_READER_BATCH_MAX)
    lock->reader_quota = RW_READER_BATCH_MAX;
}

// Initialize the lock.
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
  lock->serving_reader_ticket = 0;

  lock->reader_phase = 0;
  lock->reader_quota = 0;

  lock->name = name;
}

// Acquire shared read access.
void
acquireread(struct rwlock *lock)
{
  acquire(&lock->lk);

  // Fast path:
  // No writer active or waiting, and no queued readers
  // that must be served first.
  if (!lock->writer &&
      lock->waiting_writers == 0 &&
      lock->waiting_readers == 0 &&
      !lock->reader_phase) {

    lock->readers++;

    checkrwlock(lock);
    release(&lock->lk);
    return;
  }

  // Join the FIFO waiting-reader queue.
  uint my_ticket = lock->next_reader_ticket++;
  lock->waiting_readers++;

  checkrwlock(lock);

  for (;;) {
    // Only the oldest waiting reader can claim
    // the next reader admission slot.
    int my_turn =
        (my_ticket == lock->serving_reader_ticket);

    // Normal admission when no writers are waiting.
    int normal_admission =
        !lock->writer &&
        lock->waiting_writers == 0 &&
        !lock->reader_phase;

    // Admission through an existing bounded batch.
    int batch_admission =
        !lock->writer &&
        lock->reader_phase &&
        lock->reader_quota > 0;

    if (my_turn &&
        (normal_admission || batch_admission)) {

      lock->waiting_readers--;
      lock->serving_reader_ticket++;
      lock->readers++;

      if (batch_admission) {
        lock->reader_quota--;

        if (lock->reader_quota == 0)
          close_reader_phase(lock);
      }

      checkrwlock(lock);

      // The next queued reader or writer may now
      // be eligible to proceed.
      wakeup(lock);

      release(&lock->lk);
      return;
    }

    sleep_prepare(lock);
    release(&lock->lk);

    sleep();

    acquire(&lock->lk);
  }
}

// Release shared read access.
void
releaseread(struct rwlock *lock)
{
  acquire(&lock->lk);

  if (lock->readers < 1)
    panic("releaseread");

  lock->readers--;

  checkrwlock(lock);

  // The last reader allows an eligible writer
  // or another waiting reader to proceed.
  if (lock->readers == 0)
    wakeup(lock);

  release(&lock->lk);
}

// Acquire exclusive write access.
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

// Release exclusive write access.
void
releasewrite(struct rwlock *lock)
{
  acquire(&lock->lk);

  if (!lock->writer ||
      lock->writer_pid != myproc()->pid)
    panic("releasewrite");

  lock->writer = 0;
  lock->writer_pid = 0;

  // Advance FIFO writer queue.
  lock->serving_ticket++;

  // Give a bounded group of waiting readers
  // an opportunity before the next writer.
  if (lock->waiting_readers > 0)
    open_reader_phase(lock);
  else
    close_reader_phase(lock);

  checkrwlock(lock);

  wakeup(lock);

  release(&lock->lk);
}

// Check exclusive ownership.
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
