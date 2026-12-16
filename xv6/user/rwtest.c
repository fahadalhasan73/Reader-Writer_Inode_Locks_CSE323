
#include "kernel/types.h"
#include "kernel/stat.h"
#include "kernel/fcntl.h"
#include "user/user.h"

#define NUM_READERS 3
#define NUM_WRITERS 3
#define STARVATION_READERS 5

#define BLOCK_SIZE 256
#define READ_ITERATIONS 500
#define WRITE_ITERATIONS 300
#define STARVATION_ITERATIONS 1000

#define TEST_FILE "rwtestdata"

// --------------------------------------------------
// Common helper functions
// --------------------------------------------------

static void
fail(char *message)
{
  printf("RWTEST: FAILED: %s\n", message);
  exit(1);
}

static void
fill_buffer(char *buffer, char value)
{
  for (int i = 0; i < BLOCK_SIZE; i++)
    buffer[i] = value;
}

static int
valid_block(char *buffer)
{
  char value = buffer[0];

  if (value < 'A' || value > 'D')
    return 0;

  for (int i = 1; i < BLOCK_SIZE; i++) {
    if (buffer[i] != value)
      return 0;
  }

  return 1;
}

static void
prepare_file(void)
{
  char buffer[BLOCK_SIZE];

  unlink(TEST_FILE);

  int fd = open(TEST_FILE, O_CREATE | O_RDWR);

  if (fd < 0)
    fail("Cannot create test file");

  fill_buffer(buffer, 'A');

  if (write(fd, buffer, BLOCK_SIZE) != BLOCK_SIZE) {
    close(fd);
    fail("Cannot initialize test file");
  }

  close(fd);
}

static void
read_block(void)
{
  char buffer[BLOCK_SIZE];

  int fd = open(TEST_FILE, O_RDONLY);

  if (fd < 0)
    fail("Reader open failed");

  int n = read(fd, buffer, BLOCK_SIZE);

  close(fd);

  if (n != BLOCK_SIZE)
    fail("Incomplete read");

  if (!valid_block(buffer))
    fail("Inconsistent or corrupted data");
}

static void
write_block(char value)
{
  char buffer[BLOCK_SIZE];

  fill_buffer(buffer, value);

  int fd = open(TEST_FILE, O_WRONLY);

  if (fd < 0)
    fail("Writer open failed");

  int n = write(fd, buffer, BLOCK_SIZE);

  close(fd);

  if (n != BLOCK_SIZE)
    fail("Incomplete write");
}

static void
wait_children(int count)
{
  int failures = 0;

  for (int i = 0; i < count; i++) {
    int status = -1;

    if (wait(&status) < 0)
      fail("Child wait failed");

    if (status != 0)
      failures++;
  }

  if (failures != 0)
    fail("One or more child processes failed");
}

static void
wait_for_start(int fd)
{
  char token;

  if (read(fd, &token, 1) != 1)
    fail("Start barrier failed");

  close(fd);
}

static void
release_workers(int fd, int count)
{
  char token = 'X';

  for (int i = 0; i < count; i++) {
    if (write(fd, &token, 1) != 1)
      fail("Cannot release worker");
  }

  close(fd);
}

// --------------------------------------------------
// Test 01: Concurrent readers
// --------------------------------------------------

static void
test_readers(void)
{
  printf("\n=== Concurrent Reader Test ===\n");

  prepare_file();

  int start[2];

  if (pipe(start) < 0)
    fail("Reader barrier creation failed");

  for (int i = 0; i < NUM_READERS; i++) {
    int pid = fork();

    if (pid < 0)
      fail("Reader fork failed");

    if (pid == 0) {
      close(start[1]);
      wait_for_start(start[0]);

      for (int j = 0; j < READ_ITERATIONS; j++)
        read_block();

      exit(0);
    }
  }

  close(start[0]);
  release_workers(start[1], NUM_READERS);

  wait_children(NUM_READERS);

  unlink(TEST_FILE);

  printf("RWTEST: CONCURRENT READERS PASSED\n");
}

// --------------------------------------------------
// Test 02: Multiple writers
// --------------------------------------------------

static void
test_writers(void)
{
  printf("\n=== Exclusive Writer Test ===\n");

  prepare_file();

  int start[2];

  if (pipe(start) < 0)
    fail("Writer barrier creation failed");

  for (int i = 0; i < NUM_WRITERS; i++) {
    int pid = fork();

    if (pid < 0)
      fail("Writer fork failed");

    if (pid == 0) {
      close(start[1]);
      wait_for_start(start[0]);

      char pattern = 'B' + i;

      for (int j = 0; j < WRITE_ITERATIONS; j++)
        write_block(pattern);

      exit(0);
    }
  }

  close(start[0]);
  release_workers(start[1], NUM_WRITERS);

  wait_children(NUM_WRITERS);

  read_block();

  unlink(TEST_FILE);

  printf("RWTEST: EXCLUSIVE WRITERS PASSED\n");
}

// --------------------------------------------------
// Test 03: Mixed reader-writer data integrity
// --------------------------------------------------

static void
test_mixed(void)
{
  printf("\n=== Mixed Reader-Writer Test ===\n");

  prepare_file();

  int start[2];
  int workers = NUM_READERS + NUM_WRITERS;

  if (pipe(start) < 0)
    fail("Mixed barrier creation failed");

  for (int i = 0; i < workers; i++) {
    int pid = fork();

    if (pid < 0)
      fail("Mixed worker fork failed");

    if (pid == 0) {
      close(start[1]);
      wait_for_start(start[0]);

      if (i < NUM_READERS) {
        for (int j = 0; j < READ_ITERATIONS; j++)
          read_block();
      } else {
        char pattern = 'B' + (i - NUM_READERS);

        for (int j = 0; j < WRITE_ITERATIONS; j++)
          write_block(pattern);
      }

      exit(0);
    }
  }

  close(start[0]);
  release_workers(start[1], workers);

  wait_children(workers);

  read_block();

  unlink(TEST_FILE);

  printf("RWTEST: MIXED WORKLOAD PASSED\n");
}

// --------------------------------------------------
// Test 04: Writer progress under reader contention
// --------------------------------------------------

static void
test_writer_starvation(void)
{
  printf("\n=== Writer Progress Test ===\n");

  prepare_file();

  int ready[2];
  int start[2];

  if (pipe(ready) < 0 || pipe(start) < 0)
    fail("Starvation test pipe creation failed");

  for (int i = 0; i < STARVATION_READERS; i++) {
    int pid = fork();

    if (pid < 0)
      fail("Starvation reader fork failed");

    if (pid == 0) {
      close(ready[0]);
      close(start[1]);

      // Confirm that each reader has performed a read.
      read_block();

      char token = 'R';

      if (write(ready[1], &token, 1) != 1)
        fail("Reader readiness notification failed");

      close(ready[1]);

      wait_for_start(start[0]);

      for (int j = 0; j < STARVATION_ITERATIONS; j++)
        read_block();

      exit(0);
    }
  }

  close(ready[1]);

  // Wait until every reader has started successfully.
  for (int i = 0; i < STARVATION_READERS; i++) {
    char token;

    if (read(ready[0], &token, 1) != 1)
      fail("Reader readiness check failed");
  }

  close(ready[0]);

  int writer_pid = fork();

  if (writer_pid < 0)
    fail("Starvation writer fork failed");

  if (writer_pid == 0) {
    close(start[1]);

    wait_for_start(start[0]);

    int begin = uptime();

    write_block('D');

    int elapsed = uptime() - begin;

    printf("Writer operation completed in %d ticks\n",
           elapsed);

    exit(0);
  }

  close(start[0]);

  release_workers(start[1], STARVATION_READERS + 1);

  int writer_completed = 0;
  int readers_completed = 0;
  int readers_before_writer = -1;
  int failures = 0;

  for (int i = 0; i < STARVATION_READERS + 1; i++) {
    int status = -1;
    int pid = wait(&status);

    if (pid < 0)
      fail("Starvation test wait failed");

    if (status != 0)
      failures++;

    if (pid == writer_pid) {
      writer_completed = (status == 0);
      readers_before_writer = readers_completed;
    } else {
      readers_completed++;
    }
  }

  if (failures != 0)
    fail("Starvation test child failure");

  if (!writer_completed)
    fail("Writer did not complete successfully");

  printf("Readers reaped before writer: %d/%d\n",
         readers_before_writer, STARVATION_READERS);

  if (readers_before_writer == STARVATION_READERS)
    fail("Writer progress under contention not observed");

  read_block();

  unlink(TEST_FILE);

  printf("RWTEST: WRITER PROGRESS PASSED\n");
}

// --------------------------------------------------
// Main test execution
// --------------------------------------------------

int
main(int argc, char *argv[])
{
  printf("========================================\n");
  printf(" READER-WRITER INODE LOCK CORRECTNESS\n");
  printf("========================================\n");

  test_readers();
  test_writers();
  test_mixed();
  test_writer_starvation();

  printf("\n========================================\n");
  printf("RWTEST: ALL TESTS PASSED\n");
  printf("========================================\n");

  exit(0);
}
