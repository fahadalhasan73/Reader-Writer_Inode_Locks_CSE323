
#include "types.h"
#include "riscv.h"
#include "rwlock.h"

#include "defs.h"
#include "param.h"
#include "proc.h"

// Verify reader-writer lock invariants.
// Caller must hold lock->lk.
static void
checkrwlock(struct rwlock *lock)
{
  if (lock->readers < 0)
    panic("rwlock: negative readers");

  if (lock->writer != 0 && lock->writer != 1)
    panic("rwlock: invalid writer state");

  if (lock->writer && lock->readers != 0)
    panic("rwlock: reader writer overlap");

  if (lock->waiting_writers < 0)
    panic("rwlock: negative waiting writers");

  // A writer must have a valid owner.
  if (lock->writer && lock->writer_pid <= 0)
    panic("rwlock: invalid writer owner");

  // An inactive writer must not retain ownership.
  if (!lock->writer && lock->writer_pid != 0)
    panic("rwlock: stale writer owner");

  // Outstanding tickets must match the number of
  // waiting writers plus any active writer.
  if ((uint)lock->waiting_writers +
      (uint)lock->writer !=
      lock->next_ticket - lock->serving_ticket)
    panic("rwlock: ticket count mismatch");
}

// Initialize the reader-writer lock.
void
initrwlock(struct rwlock *lock, char *name)
{
  initlock(&lock->lk, "rwlock");

  lock->readers = 0;
  lock->writer = 0;
  lock->writer_pid = 0;
  lock->waiting_writers = 0;

  lock->next_ticket = 0;
  lock->serving_ticket = 0;

  lock->name = name;
}

// Acquire shared read access.
// Multiple readers may hold the lock simultaneously.
//
// Writer preference:
// New readers wait if any writer is waiting.
void
acquireread(struct rwlock *lock)
{
  acquire(&lock->lk);

  while (lock->writer || lock->waiting_writers > 0) {
    sleep_prepare(lock);
    release(&lock->lk);

    sleep();

    acquire(&lock->lk);
  }

  lock->readers++;

  // Verify invariants after acquiring read access.
  checkrwlock(lock);

  int active_readers = lock->readers;

  release(&lock->lk);

  // Diagnostic output for correctness testing.
  // Disable this before performance benchmarking.
  if (active_readers > 1) {
    printk("[RWLOCK] Concurrent readers: %d\n",
           active_readers);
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

  // Verify invariants after releasing read access.
  checkrwlock(lock);

  // Wake waiting writers when the final reader exits.
  if (lock->readers == 0)
    wakeup(lock);

  release(&lock->lk);
}

// Acquire exclusive write access.
//
// Writers receive FIFO tickets.
// Readers cannot enter while writers are waiting.
void
acquirewrite(struct rwlock *lock)
{
  acquire(&lock->lk);

  // Assign a unique ticket to this writer.
  uint my_ticket = lock->next_ticket++;
  lock->waiting_writers++;

  // Verify the updated waiting-writer state.
  checkrwlock(lock);

  // Wait until:
  // 1. No writer is active.
  // 2. No readers are active.
  // 3. This writer's ticket is being served.
  while (lock->writer ||
         lock->readers > 0 ||
         my_ticket != lock->serving_ticket) {

    sleep_prepare(lock);
    release(&lock->lk);

    sleep();

    acquire(&lock->lk);
  }

  // Defensive check for exclusive access.
  if (lock->writer || lock->readers != 0)
    panic("rwlock: writer overlap");

  lock->waiting_writers--;

  lock->writer = 1;
  lock->writer_pid = myproc()->pid;

  // Verify invariants after acquiring write access.
  checkrwlock(lock);

  release(&lock->lk);
}

// Release exclusive write access.
void
releasewrite(struct rwlock *lock)
{
  acquire(&lock->lk);

  // Ensure the current process owns the writer lock.
  if (lock->writer == 0 ||
      lock->writer_pid != myproc()->pid)
    panic("releasewrite");

  // Release exclusive ownership.
  lock->writer = 0;
  lock->writer_pid = 0;

  // Allow the next writer in FIFO order to proceed.
  lock->serving_ticket++;

  // Verify invariants after releasing write access.
  checkrwlock(lock);

  // Wake waiting readers and writers.
  wakeup(lock);

  release(&lock->lk);
}

// Check whether the current process owns the writer lock.
int
holdingwrite(struct rwlock *lock)
{
  int r;

  acquire(&lock->lk);

  r = lock->writer &&
      (lock->writer_pid == myproc()->pid);

  release(&lock->lk);

  return r;
}
