
import json
import re
import sys
import time

from decimal import Decimal

from .benchmark_runner import run, qemu


# ==================================================
# Expected benchmark configuration
# ==================================================

# Format:
# case_name: (readers, writers, expected_operations)

EXPECTED_CASES = {
    "read_1":       (1, 0, 4000),
    "read_2":       (2, 0, 8000),
    "read_4":       (4, 0, 16000),
    "read_8":       (8, 0, 32000),

    "write_1":      (0, 1, 1200),
    "write_2":      (0, 2, 2400),
    "write_4":      (0, 4, 4800),

    "mixed_2r1w":   (2, 1, 5400),
    "mixed_4r2w":   (4, 2, 10800),
    "mixed_6r2w":   (6, 2, 14400),
}

EXPECTED_OPERATIONS = sum(
    config[2]
    for config in EXPECTED_CASES.values()
)

BENCH_PATTERN = re.compile(
    r"^BENCH,([a-z0-9_]+),"
    r"(\d+),(\d+),(\d+),"
    r"(\d+),(\d+),(\d+)$"
)

SCORE_PATTERN = re.compile(
    r"^MODIFIED PERFORMANCE SCORE:\s*"
    r"(\d+(?:\.\d+)?)\s*/\s*100\s*$",
    re.MULTILINE
)


# ==================================================
# Custom validation exceptions
# ==================================================

class PolicyValidationError(RuntimeError):
    """Base exception for policy validation."""


class BuildValidationError(PolicyValidationError):
    """Candidate compilation failed."""


class BenchmarkValidationError(PolicyValidationError):
    """Benchmark workload validation failed."""


class ScoreValidationError(PolicyValidationError):
    """Performance score validation failed."""


# ==================================================
# JSON report helper
# ==================================================

def save_report(path, report):
    path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8"
    )


# ==================================================
# Strict benchmark log validation
# ==================================================

def validate_benchmark_log(log_path, expected_runs):

    if expected_runs < 1:
        raise BenchmarkValidationError(
            "Benchmark repetitions must be positive"
        )

    if not log_path.is_file():
        raise BenchmarkValidationError(
            f"Benchmark log missing: {log_path}"
        )

    lines = log_path.read_text(
        encoding="utf-8",
        errors="replace"
    ).splitlines()

    completed_runs = []
    current_run = None

    for raw_line in lines:

        line = normalize_benchmark_line(raw_line)

        # ------------------------------------------
        # Start a new benchmark repetition
        # ------------------------------------------

        if line == "BENCH_BEGIN":

            if current_run is not None:
                raise BenchmarkValidationError(
                    "Nested BENCH_BEGIN detected"
                )

            current_run = {}

            continue

        # ------------------------------------------
        # Complete the benchmark repetition
        # ------------------------------------------

        if line == "BENCH_END":

            if current_run is None:
                raise BenchmarkValidationError(
                    "BENCH_END without BENCH_BEGIN"
                )

            missing = (
                set(EXPECTED_CASES)
                - set(current_run)
            )

            if missing:
                raise BenchmarkValidationError(
                    f"Missing benchmark cases: "
                    f"{sorted(missing)}"
                )

            total_operations = sum(
                case["operations"]
                for case in current_run.values()
            )

            if total_operations != EXPECTED_OPERATIONS:
                raise BenchmarkValidationError(
                    f"Incorrect total operation count: "
                    f"{total_operations}"
                )

            completed_runs.append({
                "run": len(completed_runs) + 1,
                "case_count": len(current_run),
                "total_operations": total_operations,
                "cases": current_run,
            })

            current_run = None

            continue

        # ------------------------------------------
        # Ignore ordinary terminal output
        # ------------------------------------------

        if not line.startswith("BENCH,"):
            continue

        if current_run is None:
            raise BenchmarkValidationError(
                "Benchmark record outside a run"
            )

        match = BENCH_PATTERN.fullmatch(line)

        if not match:
            raise BenchmarkValidationError(
                f"Malformed benchmark record: {line}"
            )

        name = match.group(1)

        (
            readers,
            writers,
            operations,
            ticks,
            errors,
            worst_writer_ticks
        ) = map(int, match.groups()[1:])

        # ------------------------------------------
        # Validate benchmark case
        # ------------------------------------------

        if name not in EXPECTED_CASES:
            raise BenchmarkValidationError(
                f"Unexpected benchmark case: {name}"
            )

        if name in current_run:
            raise BenchmarkValidationError(
                f"Duplicate benchmark case: {name}"
            )

        (
            expected_readers,
            expected_writers,
            expected_operations
        ) = EXPECTED_CASES[name]

        # ------------------------------------------
        # Validate worker configuration
        # ------------------------------------------

        if (
            readers != expected_readers
            or writers != expected_writers
        ):
            raise BenchmarkValidationError(
                f"Incorrect worker configuration "
                f"for {name}: "
                f"{readers} readers, "
                f"{writers} writers"
            )

        # ------------------------------------------
        # Validate completed workload
        # ------------------------------------------

        if operations != expected_operations:
            raise BenchmarkValidationError(
                f"Incorrect operation count for {name}: "
                f"expected {expected_operations}, "
                f"received {operations}"
            )

        if ticks <= 0:
            raise BenchmarkValidationError(
                f"Invalid execution duration for {name}"
            )

        if errors != 0:
            raise BenchmarkValidationError(
                f"Benchmark errors in {name}: {errors}"
            )

        if writers == 0 and worst_writer_ticks != 0:
            raise BenchmarkValidationError(
                f"Unexpected writer latency for {name}"
            )

        # ------------------------------------------
        # Store validated benchmark record
        # ------------------------------------------

        current_run[name] = {
            "readers": readers,
            "writers": writers,
            "operations": operations,
            "ticks": ticks,
            "errors": errors,
            "worst_writer_ticks": worst_writer_ticks,
        }

    # ----------------------------------------------
    # Validate completed repetitions
    # ----------------------------------------------

    if current_run is not None:
        raise BenchmarkValidationError(
            "Incomplete final benchmark repetition"
        )

    if len(completed_runs) != expected_runs:
        raise BenchmarkValidationError(
            f"Expected {expected_runs} repetitions, "
            f"received {len(completed_runs)}"
        )

    total_operations = sum(
        item["total_operations"]
        for item in completed_runs
    )

    expected_total = (
        EXPECTED_OPERATIONS * expected_runs
    )

    if total_operations != expected_total:
        raise BenchmarkValidationError(
            "Incorrect total benchmark workload"
        )

    return {
        "status": "passed",
        "expected_runs": expected_runs,
        "completed_runs": len(completed_runs),
        "cases_per_run": len(EXPECTED_CASES),
        "operations_per_run": EXPECTED_OPERATIONS,
        "total_operations": total_operations,
        "total_errors": 0,
        "runs": completed_runs,
    }
def normalize_benchmark_line(raw_line):
    """
    Remove known terminal recording artifacts
    without changing benchmark data.
    """

    line = raw_line.strip()

    # Remove leading ASCII escape characters.
    line = line.lstrip("\x1b").strip()

    return line

# ==================================================
# Validate performance score
# ==================================================

def extract_score(output):

    matches = SCORE_PATTERN.findall(output)

    if len(matches) != 1:
        raise ScoreValidationError(
            "Expected exactly one performance score"
        )

    score = Decimal(matches[0])

    if not score.is_finite():
        raise ScoreValidationError(
            "Performance score is not finite"
        )

    if not Decimal("0") <= score <= Decimal("100"):
        raise ScoreValidationError(
            f"Performance score outside valid range: "
            f"{score}"
        )

    return score


# ==================================================
# Complete candidate evaluation
# ==================================================

def evaluate(root, work, d, tests, runs, timeout):

    root = root.resolve()
    work = work.resolve()
    d = d.resolve()

    d.mkdir(parents=True, exist_ok=True)

    xv6 = work / "xv6"

    start_time = time.monotonic()

    report_path = d / "validation.json"

    report = {
        "status": "running",
        "stage": "initialization",
        "build": {"status": "pending"},
        "correctness": {"status": "pending"},
        "benchmark": {"status": "pending"},
        "evaluation": {"status": "pending"},
    }

    save_report(report_path, report)

    try:

        # ==========================================
        # Stage 01: Clean and build xv6
        # ==========================================

        report["stage"] = "build"

        print(
            "\n[STAGE 01] Building candidate",
            flush=True
        )

        build_commands = [
            (["make", "clean"], "clean.log"),
            (["make", "-j2"], "build.log"),
            (["make", "fs.img"], "filesystem-build.log"),
        ]

        for command, log_name in build_commands:

            print(
                f"[BUILD] {' '.join(command)}",
                flush=True
            )

            process = run(
                command,
                xv6,
                timeout
            )

            (d / log_name).write_text(
                process.stdout,
                encoding="utf-8"
            )

            if process.returncode != 0:
                raise BuildValidationError(
                    f"Build failed: {log_name}"
                )

        report["build"] = {
            "status": "passed"
        }

        save_report(report_path, report)

        print(
            "[PASS] Candidate build successful",
            flush=True
        )

        # ==========================================
        # Stage 02: Correctness validation
        # ==========================================

        report["stage"] = "correctness"

        print(
            "\n[STAGE 02] Running correctness tests",
            flush=True
        )

        qemu(
            xv6,
            d / "correctness.log",
            tests,
            timeout
        )

        report["correctness"] = {
            "status": "passed",
            "tests": [
                command
                for command, _ in tests
            ],
        }

        save_report(report_path, report)

        print(
            "[PASS] All correctness tests passed",
            flush=True
        )

        # ==========================================
        # Stage 03: Prepare fresh benchmark image
        # ==========================================

        report["stage"] = "benchmark_preparation"

        print(
            "\n[STAGE 03] Preparing benchmark image",
            flush=True
        )

        # Correctness tests may modify the filesystem.
        # Rebuild the image before performance testing.

        (xv6 / "fs.img").unlink(missing_ok=True)

        process = run(
            ["make", "fs.img"],
            xv6,
            timeout
        )

        (d / "benchmark-image.log").write_text(
            process.stdout,
            encoding="utf-8"
        )

        if process.returncode != 0:
            raise BuildValidationError(
                "Benchmark filesystem creation failed"
            )

        # ==========================================
        # Stage 04: Execute performance benchmarks
        # ==========================================

        report["stage"] = "benchmark"

        print(
            f"\n[STAGE 04] Running "
            f"{runs} benchmark repetitions",
            flush=True
        )

        benchmark_log = d / "benchmark.log"

        qemu(
            xv6,
            benchmark_log,
            [
                ("rwbench", r"^BENCH_END\s*$")
            ] * runs,
            timeout
        )

        benchmark_report = validate_benchmark_log(
            benchmark_log,
            runs
        )

        report["benchmark"] = benchmark_report

        save_report(report_path, report)

        print(
            "[PASS] Benchmark workload validated",
            flush=True
        )

        print(
            f"[INFO] Total completed operations: "
            f"{benchmark_report['total_operations']}",
            flush=True
        )

        # ==========================================
        # Stage 05: Calculate performance score
        # ==========================================

        report["stage"] = "evaluation"

        print(
            "\n[STAGE 05] Calculating performance score",
            flush=True
        )

        evaluator = root / "evaluation/evaluate.py"

        baseline = (
            root
            / "evaluation/benchmarks/baseline.log"
        )

        results = d / "results.csv"

        if not evaluator.is_file():
            raise ScoreValidationError(
                "Evaluation script missing"
            )

        # Validate the baseline workload as well.
        baseline_report = validate_benchmark_log(
            baseline,
            runs
        )

        process = run(
            [
                sys.executable,
                str(evaluator),
                str(baseline),
                str(benchmark_log),
                "--output",
                str(results),
            ],
            work,
            timeout
        )

        (d / "evaluation.txt").write_text(
            process.stdout,
            encoding="utf-8"
        )

        if process.returncode != 0:
            raise ScoreValidationError(
                "Performance evaluator failed"
            )

        score = extract_score(process.stdout)

        if (
            not results.is_file()
            or results.stat().st_size == 0
        ):
            raise ScoreValidationError(
                "Evaluation results CSV missing or empty"
            )

        report["evaluation"] = {
            "status": "passed",
            "score": str(score),
            "baseline_runs": (
                baseline_report["completed_runs"]
            ),
            "results_file": "results.csv",
        }

        report["stage"] = "completed"
        report["status"] = "passed"

        print(
            f"\n[PASS] PERFORMANCE SCORE: "
            f"{score} / 100",
            flush=True
        )

        return score

    except Exception as exc:

        report["status"] = "failed"

        report["failure"] = {
            "stage": report["stage"],
            "type": type(exc).__name__,
            "reason": str(exc),
        }

        print(
            f"\n[FAIL] Validation failed during "
            f"{report['stage']}: {exc}",
            flush=True
        )

        raise

    finally:

        report["duration_seconds"] = round(
            time.monotonic() - start_time,
            2
        )

        save_report(report_path, report)

        print(
            f"[INFO] Validation report: {report_path}",
            flush=True
        )
