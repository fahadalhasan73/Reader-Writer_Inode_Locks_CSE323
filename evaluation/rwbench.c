#include "kernel/types.h"
#include "kernel/stat.h"
#include "kernel/fcntl.h"
#include "user/user.h"

// Identical user-space benchmark for original and modified xv6.
// Each operation includes open(), read()/write(), and close().
// Timer: xv6 uptime ticks (normally 100 ticks/second).
#define BLOCK 256
#define MAX_WORKERS 8

struct testcase {
  char *name;
  int readers;
  int writers;
  int iterations;
};

struct result {
  int ops;
  int errors;
  int worst_write_ticks;
};

static struct testcase cases[] = {
  {"read_1", 1, 0, 4000},
  {"read_2", 2, 0, 4000},
  {"read_4", 4, 0, 4000},
  {"read_8", 8, 0, 4000},
  {"write_1", 0, 1, 1200},
  {"write_2", 0, 2, 1200},
  {"write_4", 0, 4, 1200},
  {"mixed_2r1w", 2, 1, 1800},
  {"mixed_4r2w", 4, 2, 1800},
  {"mixed_6r2w", 6, 2, 1800},
};

static void
fill(char *buf, char c)
{
  for (int i = 0; i < BLOCK; i++)
    buf[i] = c;
}

static int
prepare_file(void)
{
  int fd;
  char buf[BLOCK];
  unlink("rwbenchdata");
  fd = open("rwbenchdata", O_CREATE | O_RDWR);
  if (fd < 0)
    return -1;
  fill(buf, 'A');
  int n = write(fd, buf, BLOCK);
  close(fd);
  return n == BLOCK ? 0 : -1;
}

static int
one_operation(int is_writer)
{
  char buf[BLOCK];
  int fd = open("rwbenchdata", is_writer ? O_WRONLY : O_RDONLY);
  if (fd < 0)
    return -1;
  int n;
  if (is_writer) {
    fill(buf, 'B');
    n = write(fd, buf, BLOCK);
  } else {
    n = read(fd, buf, BLOCK);
  }
  close(fd);
  if (n != BLOCK)
    return -1;
  if (!is_writer) {
    // All reads must see a complete A or B block, never a torn write.
    char expected = buf[0];
    if (expected != 'A' && expected != 'B')
      return -1;
    for (int i = 1; i < BLOCK; i++)
      if (buf[i] != expected)
        return -1;
  }
  return 0;
}

static void
worker(int is_writer, int iterations, int startfd, int resultfd)
{
  char token;
  struct result r;
  r.ops = 0;
  r.errors = 0;
  r.worst_write_ticks = 0;
  if (read(startfd, &token, 1) != 1)
    exit(2);
  close(startfd);
  for (int i = 0; i < iterations; i++) {
    int begin = is_writer ? uptime() : 0;
    int ok = one_operation(is_writer);
    if (is_writer) {
      int duration = uptime() - begin;
      if (duration > r.worst_write_ticks)
        r.worst_write_ticks = duration;
    }
    if (ok == 0)
      r.ops++;
    else
      r.errors++;
  }
  if (write(resultfd, &r, sizeof(r)) != (int)sizeof(r))
    exit(3);
  close(resultfd);
  exit(r.errors ? 1 : 0);
}

static void
run_case(struct testcase *tc)
{
  int nworkers = tc->readers + tc->writers;
  int startpipe[2], resultpipe[2];
  int total_ops = 0, errors = 0, worst = 0;
  int status, bad_exits = 0;
  char token = 'x';

  if (nworkers > MAX_WORKERS || prepare_file() < 0 ||
      pipe(startpipe) < 0 || pipe(resultpipe) < 0) {
    printf("BENCH_ERROR,%s,setup\n", tc->name);
    exit(1);
  }
  for (int i = 0; i < nworkers; i++) {
    int pid = fork();
    if (pid < 0) {
      printf("BENCH_ERROR,%s,fork\n", tc->name);
      exit(1);
    }
    if (pid == 0) {
      close(startpipe[1]);
      close(resultpipe[0]);
      worker(i >= tc->readers, tc->iterations,
             startpipe[0], resultpipe[1]);
    }
  }
  close(startpipe[0]);
  close(resultpipe[1]);

  // Include barrier release and child completion in wall-clock duration.
  int begin = uptime();
  for (int i = 0; i < nworkers; i++)
    if (write(startpipe[1], &token, 1) != 1) {
      printf("BENCH_ERROR,%s,barrier\n", tc->name);
      exit(1);
    }
  close(startpipe[1]);

  for (int i = 0; i < nworkers; i++) {
    int pid = wait(&status);
    if (pid < 0 || status != 0)
      bad_exits++;
  }
  int ticks = uptime() - begin;
  for (int i = 0; i < nworkers; i++) {
    struct result r;
    if (read(resultpipe[0], &r, sizeof(r)) != (int)sizeof(r)) {
      errors++;
      continue;
    }
    total_ops += r.ops;
    errors += r.errors;
    if (r.worst_write_ticks > worst)
      worst = r.worst_write_ticks;
  }
  close(resultpipe[0]);
  unlink("rwbenchdata");
  errors += bad_exits;
  if (ticks < 1)
    ticks = 1;
  // BENCH,case,readers,writers,operations,ticks,errors,worst_writer_ticks
  printf("BENCH,%s,%d,%d,%d,%d,%d,%d\n", tc->name,
         tc->readers, tc->writers, total_ops, ticks, errors, worst);
}

int
main(int argc, char **argv)
{
  printf("BENCH_BEGIN\n");
  for (int i = 0; i < (int)(sizeof(cases) / sizeof(cases[0])); i++)
    run_case(&cases[i]);
  printf("BENCH_END\n");
  exit(0);
}
