
"""
Run the complete evaluation pipeline using the
currently committed reference policy.

No Gemini API calls.
No generated policies.
No policy registry modifications.
"""

import subprocess
import tempfile
import traceback
import fcntl
import uuid
import yaml

from pathlib import Path
from datetime import datetime

from core.benchmark_runner import git
from core.policy_validator import evaluate


ROOT = Path(__file__).resolve().parents[1]


def main():

    # --------------------------------------------------
    # 1. Load evaluation configuration
    # --------------------------------------------------

    settings_path = (
        ROOT / "automation/config/settings.yaml"
    )

    settings = yaml.safe_load(
        settings_path.read_text(encoding="utf-8")
    )

    benchmark = settings["benchmark"]
    validation = settings["validation"]

    expected_branch = settings["project"]["branch"]

    reference_branch = (
        settings["project"]["reference_branch"]
    )

    # --------------------------------------------------
    # 2. Verify repository state
    # --------------------------------------------------

    current_branch = subprocess.check_output(
        ["git", "branch", "--show-current"],
        cwd=ROOT,
        text=True
    ).strip()

    if current_branch != expected_branch:
        raise RuntimeError(
            f"Expected branch: {expected_branch}; "
            f"Current branch: {current_branch}"
        )

    changes = subprocess.check_output(
        [
            "git", "status", "--porcelain",
            "--untracked-files=all", "--",
            "xv6/", "evaluation/"
        ],
        cwd=ROOT,
        text=True
    ).strip()

    if changes:
        raise RuntimeError(
            "Uncommitted experiment inputs detected:\n"
            + changes
        )

    base_commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True
    ).strip()

    reference_check = subprocess.run(
        [
            "git", "diff", "--quiet",
            reference_branch, base_commit, "--",
            "xv6/kernel/",
            "evaluation/evaluate.py",
            "evaluation/rwbench.c",
            "evaluation/benchmarks/baseline.log",
            "xv6/user/rwbench.c"
        ],
        cwd=ROOT
    )

    if reference_check.returncode != 0:
        raise RuntimeError(
            "Reference kernel or benchmark inputs differ, "
            "or Git comparison failed."
        )

    # --------------------------------------------------
    # 3. Prepare correctness tests
    # --------------------------------------------------

    if not validation["dedicated_test_verified"]:
        raise RuntimeError(
            "Dedicated correctness test is not verified."
        )

    tests = []

    for entry in validation["tests"]:

        command, pattern = entry.split("::", 1)

        tests.append((command, pattern))

    if not {"rwtest", "usertests"}.issubset(
        {command for command, _ in tests}
    ):
        raise RuntimeError(
            "Both rwtest and usertests are required."
        )

    runs = benchmark["runs_per_policy"]
    timeout = benchmark["timeout_seconds"]

    # --------------------------------------------------
    # 4. Create separate report directory
    # --------------------------------------------------

    timestamp = datetime.now().strftime(
        "%Y%m%d-%H%M%S"
    )

    run_id = (
        f"policy04-{timestamp}-{uuid.uuid4().hex[:8]}"
    )

    output = (
        ROOT / "automation/dry-runs" / run_id
    )

    output.mkdir(parents=True, exist_ok=False)

    # --------------------------------------------------
    # 5. Display dry-run information
    # --------------------------------------------------

    print("\n" + "=" * 60)
    print("READER-WRITER LOCK AUTOMATION DRY RUN")
    print("=" * 60)

    print(f"Branch: {current_branch}")
    print(f"Commit: {base_commit}")
    print(f"Reference: {reference_branch}")
    print(f"Benchmark repetitions: {runs}")
    print(f"Timeout per command: {timeout} seconds")
    print(f"Output directory: {output}")
    print("Gemini API calls: 0")

    print("\nConfigured correctness tests:")

    for command, pattern in tests:
        print(f" - {command}: {pattern}")

    # --------------------------------------------------
    # 6. Create temporary worktree
    # --------------------------------------------------

    try:

        with tempfile.TemporaryDirectory(
            prefix="rwopt-dry-"
        ) as temporary_directory:

            worktree = (
                Path(temporary_directory) / "tree"
            )

            print("\n[INFO] Creating detached worktree...")

            git(
                ROOT,
                "worktree",
                "add",
                "--detach",
                str(worktree),
                base_commit
            )

            try:

                # --------------------------------------
                # 7. Execute complete evaluation
                # --------------------------------------

                print("[PASS] Temporary worktree created.")
                print("[INFO] Starting full evaluation...")

                score = evaluate(
                    ROOT,
                    worktree,
                    output,
                    tests,
                    runs,
                    timeout
                )

            finally:

                # --------------------------------------
                # 8. Remove temporary worktree
                # --------------------------------------

                git(
                    ROOT,
                    "worktree",
                    "remove",
                    "--force",
                    str(worktree)
                )

                print(
                    "[PASS] Temporary worktree removed."
                )

        # ------------------------------------------------
        # 9. Generate dry-run summary
        # ------------------------------------------------

        summary = (
            "# Automation Dry Run\n\n"
            f"- Status: PASSED\n"
            f"- Branch: {current_branch}\n"
            f"- Commit: {base_commit}\n"
            f"- Reference: {reference_branch}\n"
            f"- Benchmark repetitions: {runs}\n"
            f"- Performance score: {score}/100\n"
            f"- Gemini API calls: 0\n"
            f"- Policy registry modified: No\n\n"
            "The reference policy passed the configured "
            "evaluation pipeline.\n\n"
            "The measured score is diagnostic and does "
            "not replace the historical policy score.\n"
        )

        (output / "dry-run-report.md").write_text(
            summary,
            encoding="utf-8"
        )

        print("\n" + "=" * 60)
        print("DRY RUN COMPLETED SUCCESSFULLY")
        print("=" * 60)

        print(f"Performance score: {score}/100")
        print("Gemini API calls: 0")
        print("Policy registry modified: No")
        print(f"Reports: {output}")

        return 0

    except Exception as error:

        (output / "dry-run-error.log").write_text(
            traceback.format_exc(),
            encoding="utf-8"
        )

        print("\n" + "=" * 60)
        print("DRY RUN FAILED")
        print("=" * 60)

        print(f"Error: {error}")
        print(f"Diagnostic logs: {output}")

        return 1


if __name__ == "__main__":

    registry = ROOT / "automation/registry"
    registry.mkdir(parents=True, exist_ok=True)

    lock_path = registry / ".optimizer.lock"

    with lock_path.open("a") as lock:

        try:
            fcntl.flock(
                lock,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:
            raise SystemExit(
                "Another optimizer or dry run is active."
            )

        try:
            raise SystemExit(main())

        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

