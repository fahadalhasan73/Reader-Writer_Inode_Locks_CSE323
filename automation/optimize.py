import argparse
import tempfile
import uuid
import fcntl
import re
import subprocess

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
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


def checked_score(value):
    """Reject invalid scores before any comparison or registry update."""
    try:
        score = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise RuntimeError(f"Invalid evaluation score: {value!r}") from error
    if not score.is_finite() or not 0 <= score <= 100:
        raise RuntimeError(f"Invalid evaluation score: {value!r}")
    return score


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
    stop_on_improvement = optimization.get("stop_on_improvement", False)
    continue_on_generation_failure = optimization.get(
        "continue_on_generation_failure", True
    )
    if not isinstance(stop_on_improvement, bool) or not isinstance(
        continue_on_generation_failure, bool
    ):
        parser.error("Optimization stop/continue settings must be YAML booleans")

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
    # Keep a distinct immutable-by-convention snapshot for this run's report.
    starting_best = dict(best)

    manual = manual_sources(root)

    print("\n" + "=" * 60)
    print("READER-WRITER INODE LOCK OPTIMIZER")
    print("=" * 60)

    print(f"Current branch       : {current_branch}")
    print(f"Primary model        : {config['primary_model']}")
    print(f"Maximum iterations   : {max_iterations}")
    print(f"Stop on improvement  : {stop_on_improvement}")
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
    stop_reason = "iteration_budget_exhausted"
    active_attempt = None
    active_record = None
    initial_history_count = len(history)

    def checkpoint():
        """Persist run-level progress without editing any earlier run."""
        report(
            output, starting_best, records,
            final_best=best, planned_iterations=max_iterations,
            stop_reason="running"
        )

    # --------------------------------------------------------
    # 10. Save experiment manifest
    # --------------------------------------------------------

    save(
        output / "manifest.json",
        {
            "run_id": run_id,
            "base_commit": base_commit,
            "branch": current_branch,
            "target": starting_best,
            "starting_best": starting_best,
            "stop_on_improvement": stop_on_improvement,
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
        checkpoint()

        for iteration in range(1, max_iterations + 1):

            print("\n" + "-" * 60)
            print(
                f"ITERATION {iteration}/{max_iterations}"
            )
            print("-" * 60)

            attempt = output / f"attempt-{iteration:03d}"

            # Freeze the exact acceptance target and parent for this attempt.
            parent = dict(best)
            target_score = checked_score(parent["score"])
            threshold = target_score + minimum_gain
            attempt.mkdir()
            active_record = None
            active_attempt = attempt
            print(f"Current best score: {target_score}")
            print(f"Required score: strictly greater than {threshold}")
            save(attempt / "target.json", {
                "run_id": run_id, "iteration": iteration,
                "parent": parent, "target_score": str(target_score),
                "minimum_score_gain": str(minimum_gain),
                "acceptance_threshold": str(threshold)
            })

            # ------------------------------------------------
            # 11.1 Build Gemini context
            # ------------------------------------------------

            print("[INFO] Loading historical policy context...")

            prompt = build(
                root,
                manual,
                parent,
                history,
                run_context={
                    "run_id": run_id,
                    "iteration": iteration,
                    "planned_iterations": max_iterations,
                    "starting_best": starting_best,
                    "minimum_score_gain": str(minimum_gain),
                    "acceptance_threshold": str(threshold),
                    "previous_attempt": records[-1] if records else None,
                }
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

                # This is an attempted iteration, not a generated policy.
                # Keep it separate from feedback.json (the policy registry).
                failure = {
                    "name": "No policy generated",
                    "status": "generation_failed",
                    "reason": message,
                    "run_id": run_id,
                    "iteration": iteration,
                    "archive_path": str(attempt.relative_to(root)),
                    "parent": parent,
                    "target_score": str(target_score),
                    "acceptance_threshold": str(threshold),
                    "best_after": dict(best),
                }
                save(attempt / "generation_failure.json", failure)
                records.append(failure)
                active_attempt = None
                print("[ERROR] Policy generation failed.")
                print(f"Details: {attempt / 'api_failure.txt'}")
                checkpoint()
                if not continue_on_generation_failure:
                    stop_reason = "generation_failure"
                    break
                print("[INFO] Continuing with the remaining iteration budget.")
                continue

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
                "parent": parent,
                "target_score": str(target_score),
                "acceptance_threshold": str(threshold),
                "evaluation_status": "not_evaluated",
            }
            active_record = record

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
                    record["evaluation_status"] = "duplicate"
                    raise RuntimeError('Duplicate candidate: '+record['equivalent_to'])
                record['functional_novelty'] = 'unverified_token_difference'
                seen.add(candidate_hash)
                normalized_seen[fingerprint] = record['archive_path']
                print('[PASS] Candidate differs in normalized C tokens.')
                if settings['optimization'].get('review_before_execution', True):
                    print(f'Review source in {attempt} before execution.')
                    if input('Type yes to compile and execute: ').strip().lower() != 'yes':
                        record["evaluation_status"] = "not_approved"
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

                    record["evaluation_status"] = "evaluating"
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

                        score = checked_score(score)
                        record["initial_score"] = str(score)
                        record["performance"] = performance(attempt)
                        record["evaluation_status"] = "initial_passed"
                        record["reason"] = "Initial evaluation passed; acceptance pending"
                        save(attempt / "feedback.json", record)
                        if score > threshold and optimization.get("require_confirmation", True):
                            record["evaluation_status"] = "confirming"
                            record["reason"] = "Confirmation pending"
                            save(attempt / "feedback.json", record)
                            print('[INFO] Running independent confirmation evaluation', flush=True)
                            confirmation = attempt / 'confirmation'
                            second = checked_score(evaluate(
                                root, worktree, confirmation, tests,
                                benchmark["runs_per_policy"], benchmark["timeout_seconds"]
                            ))
                            record["confirmation_score"] = str(second)
                            record["confirmation_performance"] = performance(confirmation)
                            score = min(score, second)
                            record["evaluation_status"] = "confirmed"
                            save(attempt / "feedback.json", record)
                        else:
                            record["evaluation_status"] = "initial_only"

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

                score = checked_score(score)
                previous_best = target_score
                record["score"] = str(score)
                record["score_difference"] = str(score - previous_best)

                record["reason"] = (
                    "Below acceptance threshold (initial or confirmation)"
                )

                print(f"Candidate score: {score}")
                print(f"Previous best: {previous_best}")
                print(f"Score difference: {score - previous_best}")

                if score > threshold:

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
                if record["evaluation_status"] not in ("duplicate", "not_approved"):
                    record["evaluation_status"] = "evaluation_failed"
                # Keep any measured initial/confirmation scores, but never
                # publish a partial or failed evaluation as a final score.
                record.pop("score", None)
                record.pop("score_difference", None)

            # ------------------------------------------------
            # 11.8 Persist experiment result
            # ------------------------------------------------

            record["finalized"] = True
            save(
                attempt / "feedback.json",
                record
            )

            records.append(record)

            # Refresh persistent history directly from disk.
            # No Git commit is required.

            updated_best, history = refresh(root)
            # Critical: use the actual registry winner for the next attempt.
            # Never replace the best with a worse or failed candidate.
            best = dict(updated_best)
            record["best_after"] = dict(best)
            save(attempt / "feedback.json", record)
            # Refresh again so registry/history contain the complete record.
            best, history = refresh(root)
            active_attempt = None
            active_record = None
            checkpoint()

            print(f"\nPolicy status: {record['status'].upper()}")

            if "score" in record:
                print(f"Final score: {record['score']}")

            print(f"Reason: {record['reason']}")
            print(f"Total historical AI policies: {len(history)}")
            print("[PASS] Policy history saved locally.")

            # ------------------------------------------------
            # 11.9 Record improvement and continue unless configured to stop
            # ------------------------------------------------

            if record["status"] == "accepted":

                print("\n" + "=" * 60)
                print("NEW BEST POLICY DISCOVERED")
                print("=" * 60)

                print(f"Policy: {record['name']}")
                print(f"New best score: {best['score']}")
                if stop_on_improvement:
                    stop_reason = "stopped_on_improvement"
                    print("Optimization stopped successfully (configured early stop).")
                    break
                if iteration < max_iterations:
                    print("[INFO] New winner and its measured feedback will be sent to Gemini next.")

            print(f"[INFO] Best score preserved: {best['score']}")
            if iteration < max_iterations:
                print("[INFO] Continuing optimization with the remaining iteration budget.")

    # --------------------------------------------------------
    # 12. Handle manual interruption
    # --------------------------------------------------------

    except KeyboardInterrupt:
        stop_reason = "interrupted_by_user"
        print("\n[INFO] Optimization interrupted by user.")
        print("[INFO] Existing archived results are preserved.")
    except BaseException:
        stop_reason = "pipeline_error"
        raise

    # --------------------------------------------------------
    # 13. Generate final report
    # --------------------------------------------------------

    finally:
        # If interrupted during an attempt, retain its existing source and
        # any measurements, but do not count it as successfully evaluated.
        if active_attempt is not None:
            completed = any(
                item.get("archive_path") == str(active_attempt.relative_to(root))
                for item in records
            )
            if not completed:
                # A finished feedback.json is authoritative even if the
                # interruption occurred just before the run report was written.
                if active_record is not None:
                    if not active_record.get("finalized"):
                        active_record["status"] = "rejected"
                        active_record["evaluation_status"] = "interrupted"
                        active_record["reason"] = stop_reason
                        active_record.pop("score", None)
                        active_record.pop("score_difference", None)
                    # Never downgrade a completed acceptance on interruption.
                    save(active_attempt / "feedback.json", active_record)
                    records.append(active_record)
                else:
                    interrupted_record = {
                        "name": "No policy generated",
                        "status": "interrupted",
                        "reason": stop_reason,
                        "run_id": run_id,
                        "iteration": iteration,
                        "archive_path": str(active_attempt.relative_to(root)),
                        "parent": parent,
                        "target_score": str(target_score),
                        "acceptance_threshold": str(threshold),
                        "best_after": dict(best),
                    }
                    save(active_attempt / "interruption.json", interrupted_record)
                    records.append(interrupted_record)

        final_best, final_history = refresh(root)
        # Complete trace metadata if interrupted between persistence and the
        # usual registry refresh. Only the current attempt may be written.
        if active_attempt is not None and records:
            last = records[-1]
            if last.get("archive_path") == str(active_attempt.relative_to(root)):
                last["best_after"] = dict(final_best)
                if active_record is not None:
                    save(active_attempt / "feedback.json", last)
                elif last.get("status") == "interrupted":
                    save(active_attempt / "interruption.json", last)
                final_best, final_history = refresh(root)
        report(output, starting_best, records,
               final_best=final_best, planned_iterations=max_iterations,
               stop_reason=stop_reason)

        print("\n" + "=" * 60)
        print("OPTIMIZATION SUMMARY")
        print("=" * 60)
        print(f"Requested iterations: {max_iterations}")
        print(f"Attempted iterations: {len(records)}")
        print(f"Completed iterations: {sum(r.get('evaluation_status') != 'interrupted' and r.get('status') != 'interrupted' for r in records)}")
        print(f"Generated policies this run: {len(final_history) - initial_history_count}")
        print(f"Accepted this run: {sum(r['status'] == 'accepted' for r in records)}")
        print(f"Starting best score: {starting_best['score']}")
        print(f"Current best score: {final_best['score']}")
        print(f"Total historical policies: {len(final_history)}")
        print(f"Stop reason: {stop_reason}")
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
