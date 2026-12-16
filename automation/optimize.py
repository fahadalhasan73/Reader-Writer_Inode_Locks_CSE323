import argparse
import tempfile
import uuid
import fcntl
import re
import subprocess

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from core.config_loader import ROOT, load
from core.policy_registry import refresh, save, digest
from core.context_builder import manual_sources, build, FILES
from core.gemini_client import generate
from core.benchmark_runner import git
from core.policy_validator import evaluate, performance
from core.source_analyzer import normalized_digest, index_sources
from core.report_generator import report


# ============================================================
# GIT VALIDATION
# ============================================================

def validate_experiment_inputs(root):
    """
    Require committed xv6 and evaluation inputs.

    Automation files, configuration files, registry records,
    and generated experiment outputs may remain uncommitted.
    """

    result = subprocess.run(
        [
            "git",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all"
        ],
        cwd=root,
        capture_output=True,
        check=True
    )

    entries = result.stdout.decode(
        "utf-8",
        errors="surrogateescape"
    ).split("\0")

    changed_paths = []
    index = 0

    while index < len(entries):
        entry = entries[index]
        index += 1

        if not entry:
            continue

        status = entry[:2]
        path = entry[3:]

        changed_paths.append(path)

        # Git reports an additional path for renamed
        # or copied files.
        if "R" in status or "C" in status:
            if index < len(entries):
                changed_paths.append(entries[index])
                index += 1

    blocked_changes = []

    for path in changed_paths:
        if (
            path == "xv6"
            or path.startswith("xv6/")
            or path == "evaluation"
            or path.startswith("evaluation/")
        ):
            blocked_changes.append(path)

    if blocked_changes:
        print("\n[ERROR] Uncommitted experiment inputs detected.")

        for path in sorted(set(blocked_changes)):
            print(f"  - {path}")

        print(
            "\nCommit changes to xv6/ and evaluation/ "
            "before running optimization."
        )

        print(
            "Automation files and generated results "
            "do not require commits."
        )

        raise SystemExit(1)


# ============================================================
# REGISTRY INSPECTION
# ============================================================

def inspect_registry(best, history):
    """
    Display the current best policy and historical statistics.
    """

    accepted = [
        record for record in history
        if record.get("status") == "accepted"
    ]

    rejected = [
        record for record in history
        if record.get("status") == "rejected"
    ]

    print("\n" + "=" * 60)
    print("READER-WRITER LOCK POLICY REGISTRY")
    print("=" * 60)

    print("\nCurrent best policy:")

    for key, value in best.items():
        print(f"  {key}: {value}")

    print("\nAutomated policy history:")
    print(f"  Total generated policies : {len(history)}")
    print(f"  Accepted policies        : {len(accepted)}")
    print(f"  Rejected policies        : {len(rejected)}")

    print("\nRegistry location:")
    print(f"  {ROOT / 'automation/registry'}")

    print("\nExperiment archive:")
    print(f"  {ROOT / 'automation/runs'}")

    print("\n[PASS] Policy registry inspection completed.")
    print("=" * 60)


# ============================================================
# VALIDATION TEST CONFIGURATION
# ============================================================

def load_validation_tests(settings):
    """
    Load and validate xv6 correctness test configuration.
    """

    validation = settings["validation"]

    tests = []

    for test in validation.get("tests", []):
        if "::" not in test:
            raise SystemExit(
                f"Invalid validation test format: {test}"
            )

        command, pattern = test.split("::", 1)

        command = command.strip()
        pattern = pattern.strip()

        if not command or not pattern:
            raise SystemExit(
                f"Invalid validation test: {test}"
            )

        try:
            re.compile(pattern)

        except re.error as error:
            raise SystemExit(
                f"Invalid regex for {command}: {error}"
            )

        tests.append((command, pattern))

    has_usertests = any(
        command.split()[0] == "usertests"
        for command, _ in tests
    )

    has_dedicated_test = any(
        command.split()[0] != "usertests"
        for command, _ in tests
    )

    if (
        not validation.get("dedicated_test_verified")
        or not has_usertests
        or not has_dedicated_test
    ):
        raise SystemExit(
            "Configure and verify usertests and "
            "a dedicated lock test first."
        )

    return tests


# ============================================================
# MAIN OPTIMIZATION PIPELINE
# ============================================================

def main():

    # --------------------------------------------------------
    # 1. Command-line arguments
    # --------------------------------------------------------

    parser = argparse.ArgumentParser(
        description=(
            "Gemini-powered Reader-Writer "
            "Inode Lock Optimizer"
        )
    )

    parser.add_argument(
        "--iterations",
        type=int,
        help="Maximum number of candidate policies"
    )

    parser.add_argument(
        "--model",
        help="Override the configured primary Gemini model"
    )

    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Inspect persistent policy history without optimization"
    )

    args = parser.parse_args()

    root = ROOT

    # --------------------------------------------------------
    # 2. Load configuration
    # --------------------------------------------------------

    config, settings, api_key = load()

    optimization = settings["optimization"]
    benchmark = settings["benchmark"]

    max_iterations = (
        args.iterations
        if args.iterations is not None
        else optimization["max_iterations"]
    )

    minimum_gain = Decimal(
        str(optimization["minimum_score_gain"])
    )

    if (
        max_iterations < 1
        or not minimum_gain.is_finite()
        or minimum_gain < 0
    ):
        parser.error(
            "Invalid iteration budget or minimum score gain"
        )

    if args.model:
        config["primary_model"] = args.model

    # --------------------------------------------------------
    # 3. Inspection mode
    #
    # No clean working tree requirement.
    # No branch restriction.
    # No Gemini generation.
    # No compilation or benchmarking.
    # --------------------------------------------------------

    if args.inspect:

        best, history = refresh(root)

        inspect_registry(best, history)

        return

    # --------------------------------------------------------
    # 4. Verify automation branch
    # --------------------------------------------------------

    current_branch = git(
        root,
        "branch",
        "--show-current"
    ).strip()

    expected_branch = settings["project"]["branch"]

    if current_branch != expected_branch:
        raise SystemExit(
            f"Switch to configured automation branch: "
            f"{expected_branch}"
        )

    # --------------------------------------------------------
    # 5. Validate committed experiment inputs
    # --------------------------------------------------------

    validate_experiment_inputs(root)

    # --------------------------------------------------------
    # 6. Load historical policies
    #
    # Manual policies: Git branches
    # Automated policies: Local filesystem
    # --------------------------------------------------------

    best, history = refresh(root)

    manual = manual_sources(root)

    print("\n" + "=" * 60)
    print("READER-WRITER INODE LOCK OPTIMIZER")
    print("=" * 60)

    print(f"Current branch       : {current_branch}")
    print(f"Primary model        : {config['primary_model']}")
    print(f"Maximum iterations   : {max_iterations}")
    print(f"Minimum score gain   : {minimum_gain}")
    print(f"Benchmark runs       : {benchmark['runs_per_policy']}")
    print(f"Historical AI policies: {len(history)}")
    print(f"Current best score   : {best['score']}")

    # --------------------------------------------------------
    # 7. Verify correctness test configuration
    # --------------------------------------------------------

    tests = load_validation_tests(settings)

    # --------------------------------------------------------
    # 8. Build duplicate detection history
    # --------------------------------------------------------

    seen = {
        digest(candidate)
        for candidate in manual.values()
    }

    seen.update(
        record["hash"]
        for record in history
        if record.get("hash")
    )

    # --------------------------------------------------------
    # 9. Create unique experiment directory
    # --------------------------------------------------------

    normalized_seen = index_sources(root, manual, history)

    run_id = (
        datetime.now(timezone.utc).strftime(
            "%Y%m%d-%H%M%S"
        )
        + "-"
        + uuid.uuid4().hex[:8]
    )

    output = root / "automation/runs" / run_id

    output.mkdir(
        parents=True,
        exist_ok=False
    )

    base_commit = git(
        root,
        "rev-parse",
        "HEAD"
    ).strip()

    records = []

    # --------------------------------------------------------
    # 10. Save experiment manifest
    # --------------------------------------------------------

    save(
        output / "manifest.json",
        {
            "run_id": run_id,
            "base_commit": base_commit,
            "branch": current_branch,
            "target": best,
            "models": config,
            "settings": settings,
            "iterations": max_iterations,
            "historical_policy_count": len(history)
        }
    )

    print(f"\nExperiment ID: {run_id}")
    print(f"Base commit: {base_commit}")
    print(f"Target score: {best['score']}")
    print(f"Output directory: {output}")

    # --------------------------------------------------------
    # 11. Optimization loop
    # --------------------------------------------------------

    try:

        for iteration in range(1, max_iterations + 1):

            print("\n" + "-" * 60)
            print(
                f"ITERATION {iteration}/{max_iterations}"
            )
            print("-" * 60)

            attempt = output / f"attempt-{iteration:03d}"

            attempt.mkdir()

            # ------------------------------------------------
            # 11.1 Build Gemini context
            # ------------------------------------------------

            print("[INFO] Loading historical policy context...")

            prompt = build(
                root,
                manual,
                best,
                history
            )

            (attempt / "prompt.txt").write_text(
                prompt,
                encoding="utf-8"
            )

            # ------------------------------------------------
            # 11.2 Generate candidate policy
            # ------------------------------------------------

            print("[INFO] Requesting a new policy from Gemini...")

            try:

                candidate, model = generate(
                    api_key,
                    config,
                    prompt,
                    attempt
                )

            except Exception as error:

                message = (
                    type(error).__name__
                    + ": "
                    + str(error).replace(
                        api_key,
                        "[REDACTED]"
                    )
                )

                (attempt / "api_failure.txt").write_text(
                    message,
                    encoding="utf-8"
                )

                print("[ERROR] Policy generation failed.")
                print(f"Details: {attempt / 'api_failure.txt'}")

                break

            # ------------------------------------------------
            # 11.3 Generate policy hash
            # ------------------------------------------------

            candidate_hash = digest(candidate)

            record = {
                "name": candidate["name"],
                "rationale": candidate["rationale"],
                "model": model,
                "hash": candidate_hash,
                "status": "rejected",
                "run_id": run_id,
                "iteration": iteration,
                "archive_path": str(
                    attempt.relative_to(root)
                ),
                "parent": best
            }

            record.update({k: candidate[k] for k in ('algorithm_family','functional_changes','optimization_targets','expected_improvements','correctness_argument','potential_tradeoffs')})
            fingerprint = normalized_digest(candidate)
            record['normalized_hash'] = fingerprint
            print(f"Generated policy: {candidate['name']}")
            print(f"Gemini model: {model}")

            # ------------------------------------------------
            # 11.4 Archive generated policy immediately
            # ------------------------------------------------

            save(
                attempt / "candidate.json",
                candidate
            )

            for file_path, key in zip(
                FILES,
                ("rwlock_c", "rwlock_h")
            ):

                filename = Path(file_path).name

                (attempt / filename).write_text(
                    candidate[key],
                    encoding="utf-8"
                )

            record["reason"] = (
                "Interrupted or not yet evaluated"
            )

            save(
                attempt / "feedback.json",
                record
            )

            # ------------------------------------------------
            # 11.5 Duplicate detection
            # ------------------------------------------------

            try:

                if fingerprint in normalized_seen or candidate_hash in seen:
                    record.update(functional_novelty=False, equivalent_to=normalized_seen.get(fingerprint,'exact source hash'))
                    raise RuntimeError('Duplicate candidate: '+record['equivalent_to'])
                record['functional_novelty'] = 'unverified_token_difference'
                seen.add(candidate_hash)
                normalized_seen[fingerprint] = record['archive_path']
                print('[PASS] Candidate differs in normalized C tokens.')
                if settings['optimization'].get('review_before_execution', True):
                    print(f'Review source in {attempt} before execution.')
                    if input('Type yes to compile and execute: ').strip().lower() != 'yes':
                        raise RuntimeError('Candidate not approved for execution')

                # --------------------------------------------
                # 11.6 Create temporary Git worktree
                # --------------------------------------------

                with tempfile.TemporaryDirectory(
                    prefix="rwopt-"
                ) as temporary_directory:

                    worktree = (
                        Path(temporary_directory) / "tree"
                    )

                    print("[INFO] Creating temporary worktree...")

                    git(
                        root,
                        "worktree",
                        "add",
                        "--detach",
                        str(worktree),
                        base_commit
                    )

                    try:

                        # ------------------------------------
                        # Apply generated kernel implementation
                        # ------------------------------------

                        for file_path, key in zip(
                            FILES,
                            ("rwlock_c", "rwlock_h")
                        ):

                            (worktree / file_path).write_text(
                                candidate[key],
                                encoding="utf-8"
                            )

                        print("[INFO] Candidate implementation applied.")

                        # ------------------------------------
                        # Compile, validate and benchmark
                        # ------------------------------------

                        print("[INFO] Starting candidate evaluation...")

                        score = evaluate(
                            root,
                            worktree,
                            attempt,
                            tests,
                            benchmark["runs_per_policy"],
                            benchmark["timeout_seconds"]
                        )

                        record['initial_score'] = str(score)
                        record['score'] = str(score)
                        record['performance'] = performance(attempt)
                        save(attempt / 'feedback.json', record)
                        if score > Decimal(str(best['score'])) + minimum_gain and settings['optimization'].get('require_confirmation', True):
                            print('[INFO] Running independent confirmation evaluation', flush=True)
                            confirmation = attempt / 'confirmation'
                            second = evaluate(root, worktree, confirmation, tests, benchmark['runs_per_policy'], benchmark['timeout_seconds'])
                            record['confirmation_score'] = str(second)
                            record['confirmation_performance'] = performance(confirmation)
                            score = min(score, second)
                            record["score"] = str(score)
                            save(attempt / "feedback.json", record)

                    finally:

                        git(
                            root,
                            "worktree",
                            "remove",
                            "--force",
                            str(worktree)
                        )

                        print("[INFO] Temporary worktree removed.")

                # --------------------------------------------
                # 11.7 Evaluate performance
                # --------------------------------------------

                score = Decimal(str(score))

                if (
                    not score.is_finite()
                    or score < 0
                    or score > 100
                ):
                    raise RuntimeError(
                        f"Invalid evaluation score: {score}"
                    )

                previous_best = Decimal(
                    str(best["score"])
                )

                record["score"] = str(score)

                record["reason"] = (
                    "Below acceptance threshold (initial or confirmation)"
                )

                print(f"Candidate score: {score}")
                print(f"Previous best: {previous_best}")
                print(f"Score difference: {score - previous_best}")

                if score > previous_best + minimum_gain:

                    record.update(
                        status="accepted",
                        reason=(
                            "Passed configured tests "
                            "and score threshold"
                        )
                    )

            except Exception as error:

                record["reason"] = str(error).replace(
                    api_key,
                    "[REDACTED]"
                )

            # ------------------------------------------------
            # 11.8 Persist experiment result
            # ------------------------------------------------

            save(
                attempt / "feedback.json",
                record
            )

            records.append(record)

            # Refresh persistent history directly from disk.
            # No Git commit is required.

            updated_best, history = refresh(root)

            print(f"\nPolicy status: {record['status'].upper()}")

            if "score" in record:
                print(f"Final score: {record['score']}")

            print(f"Reason: {record['reason']}")
            print(f"Total historical AI policies: {len(history)}")
            print("[PASS] Policy history saved locally.")

            # ------------------------------------------------
            # 11.9 Stop if a better policy is discovered
            # ------------------------------------------------

            if record["status"] == "accepted":

                print("\n" + "=" * 60)
                print("NEW BEST POLICY DISCOVERED")
                print("=" * 60)

                print(f"Policy: {record['name']}")
                print(f"New best score: {updated_best['score']}")
                print("Optimization stopped successfully.")

                break

            print("[INFO] Continuing optimization if budget remains.")

    # --------------------------------------------------------
    # 12. Handle manual interruption
    # --------------------------------------------------------

    except KeyboardInterrupt:

        print("\n[INFO] Optimization interrupted by user.")
        print("[INFO] Existing archived results are preserved.")

    # --------------------------------------------------------
    # 13. Generate final report
    # --------------------------------------------------------

    finally:

        try:

            report(
                output,
                best,
                records
            )

        finally:

            final_best, final_history = refresh(root)

            print("\n" + "=" * 60)
            print("OPTIMIZATION SUMMARY")
            print("=" * 60)

            print(f"Completed iterations: {len(records)}")
            print(f"Starting best score: {best['score']}")
            print(f"Current best score: {final_best['score']}")
            print(f"Total historical policies: {len(final_history)}")
            print(f"Report: {output / 'report.md'}")

            print("\nAll available experiment results are saved.")
            print("No Git commit is required to reuse them.")
            print("=" * 60)


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

if __name__ == "__main__":

    registry_directory = ROOT / "automation/registry"
    runs_directory = ROOT / "automation/runs"

    registry_directory.mkdir(
        parents=True,
        exist_ok=True
    )

    runs_directory.mkdir(
        parents=True,
        exist_ok=True
    )

    lock_path = registry_directory / ".optimizer.lock"

    with lock_path.open("a") as lock:

        try:

            fcntl.flock(
                lock,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:

            raise SystemExit(
                "Another optimizer instance is currently running."
            )

        try:

            main()

        finally:

            fcntl.flock(
                lock,
                fcntl.LOCK_UN
            )
