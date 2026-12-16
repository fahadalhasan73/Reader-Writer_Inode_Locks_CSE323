
import os
import re
import time
import subprocess
import pexpect


# ==================================================
# Terminal patterns
# ==================================================

SHELL_PROMPT = r"(?m)^\$ "

KERNEL_PANIC = r"(?im)^.*\bpanic\s*:.*"

EXEC_FAILURE = r"(?im)^.*\bexec\s+.*\s+failed\b.*"


# ==================================================
# Custom exceptions
# ==================================================

class BenchmarkRunnerError(RuntimeError):
    """Base exception for execution failures."""


class QEMUStartupError(BenchmarkRunnerError):
    """QEMU failed to reach the xv6 shell."""


class QEMUTimeoutError(BenchmarkRunnerError):
    """An xv6 command exceeded its timeout."""


class QEMUTerminationError(BenchmarkRunnerError):
    """QEMU terminated unexpectedly."""


class KernelPanicError(BenchmarkRunnerError):
    """The xv6 kernel encountered a panic."""


class CommandValidationError(BenchmarkRunnerError):
    """A guest command failed output validation."""


# ==================================================
# Environment management
# ==================================================

def clean_env():
    sensitive_patterns = (
        "KEY",
        "TOKEN",
        "SECRET",
        "PASSWORD",
        "CREDENTIAL",
    )

    return {
        key: value
        for key, value in os.environ.items()
        if not any(
            pattern in key.upper()
            for pattern in sensitive_patterns
        )
    }


# ==================================================
# Host command execution
# ==================================================

def run(args, cwd, timeout=600):
    try:
        return subprocess.run(
            args,
            cwd=cwd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
            env=clean_env(),
        )

    except subprocess.TimeoutExpired as exc:
        raise BenchmarkRunnerError(
            f"Host command timed out after "
            f"{timeout} seconds: {' '.join(map(str, args))}"
        ) from exc

    except OSError as exc:
        raise BenchmarkRunnerError(
            f"Unable to execute host command: {args[0]}"
        ) from exc


# ==================================================
# Git command execution
# ==================================================

def git(root, *args):
    process = run(
        ["git", *args],
        root,
    )

    if process.returncode != 0:
        raise BenchmarkRunnerError(
            f"Git command failed: git {' '.join(args)}\n"
            f"{process.stdout}"
        )

    return process.stdout


# ==================================================
# Output normalization
# ==================================================

def normalize_output(output):
    return (
        output
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


# ==================================================
# Command-specific failure detection
# ==================================================

def validate_output(command, required, output):
    output = normalize_output(output)

    if re.search(KERNEL_PANIC, output):
        raise KernelPanicError(
            f"Kernel panic during: {command}"
        )

    if re.search(EXEC_FAILURE, output):
        raise CommandValidationError(
            f"Guest executable failed: {command}"
        )

    command_name = command.strip().split()[0]

    failure_patterns = {
        "rwtest": [
            r"(?im)^RWTEST:\s*FAILED\b",
        ],

        "usertests": [
            r"(?im)^\s*SOME TESTS FAILED\b",
            r"(?im)^\s*TESTS FAILED\b",
            r"(?im)^\s*test\s+.*:\s*FAILED\b",
        ],

        "rwbench": [
            r"(?im)^\s*(?:BENCH_ERROR|BENCH_FAIL)\b",
        ],
    }

    for pattern in failure_patterns.get(command_name, []):
        if re.search(pattern, output):
            raise CommandValidationError(
                f"Failure marker detected during: {command}"
            )

    if not re.search(required, output, re.M):
        raise CommandValidationError(
            f"Required success marker missing for: {command}\n"
            f"Expected pattern: {required}"
        )


# ==================================================
# Wait for the xv6 shell
# ==================================================

def wait_for_shell(child, command, timeout, startup=False):
    result = child.expect(
        [
            SHELL_PROMPT,
            KERNEL_PANIC,
            pexpect.EOF,
            pexpect.TIMEOUT,
        ],
        timeout=timeout,
    )

    if result == 0:
        return normalize_output(child.before or "")

    if result == 1:
        raise KernelPanicError(
            f"Kernel panic detected during: {command}"
        )

    if result == 2:
        if startup:
            raise QEMUStartupError(
                "QEMU terminated before reaching the xv6 shell"
            )

        raise QEMUTerminationError(
            f"QEMU terminated during: {command}"
        )

    if startup:
        raise QEMUStartupError(
            f"xv6 shell did not appear within "
            f"{timeout} seconds"
        )

    raise QEMUTimeoutError(
        f"Command exceeded {timeout} seconds: {command}"
    )


# ==================================================
# QEMU cleanup
# ==================================================

def shutdown_qemu(child):
    if child is None:
        return

    try:
        if child.isalive():
            # QEMU escape sequence: Ctrl+A, then X.
            child.send("\x01x")

            try:
                child.expect(
                    pexpect.EOF,
                    timeout=10,
                )

            except pexpect.TIMEOUT:
                pass

    finally:
        child.close(force=True)


# ==================================================
# Automated QEMU execution
# ==================================================

def qemu(xv6, log, commands, timeout):
    log.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    commands = list(commands)

    # Validate configuration before starting QEMU.
    for command, required in commands:
        if not command.strip():
            raise ValueError("Empty guest command")

        re.compile(required)

    child = None
    session_start = time.monotonic()

    print(
        f"[QEMU] Starting xv6: {xv6}",
        flush=True,
    )

    print(
        f"[QEMU] Terminal log: {log}",
        flush=True,
    )

    with log.open("w", encoding="utf-8") as log_file:
        try:
            child = pexpect.spawn(
                "make",
                ["qemu"],
                cwd=str(xv6),
                env=clean_env(),
                encoding="utf-8",
                codec_errors="replace",
                timeout=timeout,
            )

            child.logfile_read = log_file

            # Wait until xv6 has successfully booted.
            wait_for_shell(
                child,
                command="xv6 startup",
                timeout=timeout,
                startup=True,
            )

            print(
                "[PASS] xv6 shell initialized",
                flush=True,
            )

            total_commands = len(commands)

            for index, (command, required) in enumerate(
                commands,
                start=1,
            ):
                print(
                    f"[QEMU] Command "
                    f"{index}/{total_commands}: {command}",
                    flush=True,
                )

                command_start = time.monotonic()

                child.sendline(command)

                output = wait_for_shell(
                    child,
                    command=command,
                    timeout=timeout,
                )

                validate_output(
                    command,
                    required,
                    output,
                )

                elapsed = (
                    time.monotonic() - command_start
                )

                print(
                    f"[PASS] {command} "
                    f"completed in {elapsed:.2f} seconds",
                    flush=True,
                )

                log_file.flush()

            elapsed = time.monotonic() - session_start

            print(
                f"[PASS] QEMU session completed "
                f"in {elapsed:.2f} seconds",
                flush=True,
            )

        except BenchmarkRunnerError as exc:
            print(
                f"[FAIL] {exc}",
                flush=True,
            )

            print(
                f"[INFO] Inspect terminal log: {log}",
                flush=True,
            )

            raise

        except pexpect.ExceptionPexpect as exc:
            raise BenchmarkRunnerError(
                f"QEMU interaction failed: {exc}"
            ) from exc

        finally:
            shutdown_qemu(child)

            log_file.flush()

            print(
                "[QEMU] Session closed",
                flush=True,
            )
