"""Offline regression tests of the V4 orchestration.

The real optimizer, registry, prompt builder, and report generator run against
a temporary fixture. Gemini, QEMU, Git worktrees, config loading and source
fingerprinting are mocked. No project files or historical runs are modified.
This is a control-flow test, not a test of C code or the real fingerprinting
and benchmark implementations.
"""
import contextlib
import csv
import hashlib
import importlib
import io
import json
import shutil
import sys
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch


def make_candidate(number):
    candidate = {
        "name": f"Candidate {number}",
        "rationale": f"Fixture rationale {number}",
        "rwlock_c": f"int fixture_{number} = {number};\n",
        "rwlock_h": f"#define FIXTURE_VALUE {number}\n",
    }
    for key in ("algorithm_family", "functional_changes", "optimization_targets",
                "expected_improvements", "correctness_argument", "potential_tradeoffs"):
        candidate[key] = f"Fixture {key} {number}"
    return candidate


def normalized(candidate):
    return hashlib.sha256(
        ("".join(candidate["rwlock_c"].split()) + "\0" +
         "".join(candidate["rwlock_h"].split())).encode()
    ).hexdigest()


def source_from_archive(root, record):
    directory = root / record["archive_path"]
    return {"rwlock_c": (directory / "rwlock.c").read_text(),
            "rwlock_h": (directory / "rwlock.h").read_text()}


def index_sources(root, manual, history):
    result = {normalized(c): branch for branch, c in manual.items()}
    for record in history:
        try:
            result[normalized(source_from_archive(root, record))] = record["archive_path"]
        except FileNotFoundError:
            pass
    return result


def module(name, **attrs):
    obj = types.ModuleType(name)
    obj.__dict__.update(attrs)
    return obj


def read(path):
    return json.loads(path.read_text())


def snapshot(directory):
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in directory.rglob("*") if path.is_file()
    }


class FullIterationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runs = self.root / "automation/runs"
        self.runs.mkdir(parents=True)
        (self.root / "evaluation").mkdir()
        (self.root / "evaluation/summary.csv").write_text(
            "policy_id,policy_name,branch,total_score\n"
            "baseline,Original xv6,eval-baseline,50.00\n"
            "policy_04,Manual reference,policy/04-adaptive-writer-aware,53.11\n"
        )
        self.previous = self.runs / "20260101-000000-previous" / "attempt-001"
        self.previous.mkdir(parents=True)
        code = make_candidate(100)
        (self.previous / "rwlock.c").write_text(code["rwlock_c"])
        (self.previous / "rwlock.h").write_text(code["rwlock_h"])
        (self.previous / "feedback.json").write_text(json.dumps({
            "name": "Previous AI winner", "status": "accepted", "score": "59.69",
            "hash": "historical-fixture-hash",
        }))
        (self.previous / "evaluation.txt").write_text("Previous measured score 59.69\n")
        self.old = snapshot(self.previous.parent)
        self.prompts = []
        self.candidates = []
        self.scores = {}
        self.eval_calls = []
        self.config = {"primary_model": "mock", "fallback_models": []}
        self.settings = {
            "project": {"branch": "automation/gemini-optimizerUpdated"},
            "optimization": {
                "max_iterations": 5, "minimum_score_gain": 0.0,
                "stop_on_improvement": False, "continue_on_generation_failure": True,
                "require_confirmation": True, "review_before_execution": False,
            },
            "benchmark": {"runs_per_policy": 3, "timeout_seconds": 900},
            "validation": {"dedicated_test_verified": True, "tests": [
                "rwtest::^RWTEST: ALL TESTS PASSED$", "usertests::^ALL TESTS PASSED$"
            ]},
        }
        stubs = {
            "core.config_loader": module("core.config_loader", ROOT=self.root, load=self.load),
            "core.gemini_client": module("core.gemini_client", generate=self.generate),
            "core.benchmark_runner": module("core.benchmark_runner", git=self.git),
            "core.policy_validator": module(
                "core.policy_validator", evaluate=self.evaluate,
                performance=lambda d: {"criteria": {}, "cases": []}),
            "core.source_analyzer": module(
                "core.source_analyzer", normalized_digest=normalized,
                source_from_archive=source_from_archive, index_sources=index_sources),
        }
        self.module_patch = patch.dict(sys.modules, stubs)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        for name in ("optimize", "core.context_builder", "core.policy_registry",
                     "core.report_generator"):
            sys.modules.pop(name, None)
        self.optimizer = importlib.import_module("optimize")
        self.optimizer.validate_experiment_inputs = lambda root: None
        self.registry = importlib.import_module("core.policy_registry")

    def load(self):
        return dict(self.config), self.settings, "mock-key-not-a-real-secret"

    def git(self, root, *args):
        if args == ("branch", "--show-current"):
            return "automation/gemini-optimizerUpdated\n"
        if args == ("rev-parse", "HEAD"):
            return "fixture-base-commit\n"
        if args[0] == "show":
            branch, filename = args[1].split(":", 1)
            number = ["feature/rw-inode-lock", "policy/02-adaptive-batching",
                      "policy/03-phase-fair", "policy/04-adaptive-writer-aware"].index(branch) + 200
            code = make_candidate(number)
            return code["rwlock_c" if filename.endswith(".c") else "rwlock_h"]
        if args[:2] == ("worktree", "add"):
            (Path(args[3]) / "xv6/kernel").mkdir(parents=True)
            return ""
        if args[:2] == ("worktree", "remove"):
            shutil.rmtree(args[3])
            return ""
        raise AssertionError(f"Unexpected Git call: {args}")

    def generate(self, key, cfg, prompt, directory):
        self.prompts.append(json.loads(prompt.split("\n", 1)[1]))
        item = self.candidates.pop(0)
        if isinstance(item, BaseException):
            raise item
        return make_candidate(item), "mock"

    def evaluate(self, root, work, directory, tests, runs, timeout):
        # Verify the mock sees the exact archived candidate applied to worktree.
        attempt = directory.parent if directory.name == "confirmation" else directory
        self.assertEqual((work / "xv6/kernel/rwlock.c").read_bytes(),
                         (attempt / "rwlock.c").read_bytes())
        self.assertEqual((work / "xv6/kernel/rwlock.h").read_bytes(),
                         (attempt / "rwlock.h").read_bytes())
        candidate = read(attempt / "candidate.json")
        key = (candidate["name"], directory.name == "confirmation")
        self.eval_calls.append(key)
        result = self.scores[key]
        directory.mkdir(parents=True, exist_ok=True)
        if isinstance(result, BaseException):
            raise result
        (directory / "evaluation.txt").write_text(f"Measured fixture score: {result}\n")
        return Decimal(str(result))

    def run_optimizer(self, iterations):
        existing = set(self.runs.iterdir())
        with patch.object(sys, "argv", ["optimize.py", "--iterations", str(iterations)]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.optimizer.main()
        new = set(self.runs.iterdir()) - existing
        self.assertEqual(len(new), 1)
        run = new.pop()
        self.assertEqual(snapshot(self.previous.parent), self.old,
                         "An archived earlier experiment was modified")
        return run

    def fixtures(self, candidates, score_pairs):
        self.candidates = list(candidates)
        self.scores = {}
        for candidate, initial, confirmation in score_pairs:
            self.scores[(f"Candidate {candidate}", False)] = initial
            if confirmation is not None:
                self.scores[(f"Candidate {candidate}", True)] = confirmation

    def test_all_five_iterations_dynamic_target_and_future_run(self):
        self.fixtures([1, 2, 3, 4, 5], [
            (1, "62.00", "61.00"),
            (2, "60.90", None),  # Beats start, not the current best.
            (3, "64.00", "63.00"),
            (4, "65.00", "62.90"),  # Initial winner fails confirmation.
            (5, "63.00", None),  # Equal score is not an improvement.
        ])
        run = self.run_optimizer(5)
        self.assertEqual([p["best"]["score"] for p in self.prompts],
                         ["59.69", "61.00", "61.00", "63.00", "63.00"])
        self.assertEqual(self.prompts[1]["reference"]["rwlock_c"], make_candidate(1)["rwlock_c"])
        self.assertEqual(self.prompts[3]["reference"]["rwlock_c"], make_candidate(3)["rwlock_c"])
        self.assertEqual(self.prompts[1]["run_context"]["previous_attempt"]["status"], "accepted")
        self.assertEqual(self.prompts[2]["run_context"]["previous_attempt"]["status"], "rejected")
        self.assertIn("confirmation/evaluation.txt", self.prompts[1]["reference_evaluation"])
        records = [read(run / f"attempt-{i:03d}/feedback.json") for i in range(1, 6)]
        self.assertEqual([p["status"] for p in records],
                         ["accepted", "rejected", "accepted", "rejected", "rejected"])
        self.assertEqual([p["target_score"] for p in records],
                         ["59.69", "61.00", "61.00", "63.00", "63.00"])
        self.assertEqual([p["best_after"]["score"] for p in records],
                         ["61.00", "61.00", "63.00", "63.00", "63.00"])
        self.assertEqual(records[3]["score"], "62.90")
        self.assertEqual(read(run / "manifest.json")["starting_best"]["score"], "59.69")
        summary = read(run / "run_summary.json")
        self.assertEqual(summary["attempted_iterations"], 5)
        self.assertEqual(summary["accepted_policies"], 2)
        self.assertEqual(summary["best_new_policy"]["iteration"], 3)
        self.assertEqual(summary["final_best"]["score"], "63.00")
        self.assertEqual(summary["stop_reason"], "iteration_budget_exhausted")
        with (run / "iterations.csv").open() as f:
            self.assertEqual(len(list(csv.DictReader(f))), 5)
        self.assertEqual(len(self.eval_calls), 8)
        original_run_bytes = snapshot(run)
        self.fixtures([6], [(6, "62.00", None)])
        second_run = self.run_optimizer(1)
        self.assertEqual(self.prompts[-1]["best"]["score"], "63.00")
        self.assertEqual(read(second_run / "run_summary.json")["final_best"]["score"], "63.00")
        self.assertEqual(snapshot(run), original_run_bytes)
        self.assertEqual(len(self.registry.refresh(self.root)[1]), 7)

    def test_failure_duplicate_and_lower_score_do_not_lose_winner(self):
        self.fixtures([RuntimeError("API unavailable"), 100, 7, 8, 9], [
            (7, "60.00", RuntimeError("confirmation failed")),
            (8, RuntimeError("correctness failed"), None),
            (9, "60.50", "60.25"),
        ])
        run = self.run_optimizer(5)
        self.assertTrue((run / "attempt-001/generation_failure.json").exists())
        self.assertFalse((run / "attempt-001/feedback.json").exists())
        self.assertEqual(self.prompts[1]["run_context"]["previous_attempt"]["status"], "generation_failed")
        self.assertEqual(read(run / "attempt-002/feedback.json")["evaluation_status"], "duplicate")
        self.assertNotIn("score", read(run / "attempt-002/feedback.json"))
        partial = read(run / "attempt-003/feedback.json")
        self.assertEqual(partial["initial_score"], "60.00")
        self.assertNotIn("score", partial)
        self.assertEqual(partial["status"], "rejected")
        self.assertEqual(read(run / "attempt-004/feedback.json")["evaluation_status"], "evaluation_failed")
        summary = read(run / "run_summary.json")
        self.assertEqual(summary["attempted_iterations"], 5)
        self.assertEqual(summary["generation_failures"], 1)
        self.assertEqual(summary["generated_policies"], 4)
        self.assertEqual(summary["final_best"]["score"], "60.25")
        self.assertEqual(len(self.registry.refresh(self.root)[1]), 5)

    def test_explicit_old_early_stop_option(self):
        self.settings["optimization"]["stop_on_improvement"] = True
        self.fixtures([1, 2, 3], [(1, "62.00", "61.00")])
        run = self.run_optimizer(3)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(read(run / "run_summary.json")["stop_reason"], "stopped_on_improvement")

    def test_rejected_all_keeps_original_best(self):
        self.fixtures([1, 2], [(1, "50.0", None), (2, "59.69", None)])
        run = self.run_optimizer(2)
        summary = read(run / "run_summary.json")
        self.assertEqual(summary["final_best"]["score"], "59.69")
        self.assertIsNone(summary["best_new_policy"])
        self.assertEqual(summary["accepted_policies"], 0)

    def test_minimum_gain_is_applied_to_latest_best(self):
        self.settings["optimization"]["minimum_score_gain"] = 0.5
        self.fixtures([1, 2, 3], [
            (1, "60.19", None), (2, "60.20", "60.20"), (3, "60.70", None),
        ])
        run = self.run_optimizer(3)
        self.assertEqual([p["goal"]["acceptance_threshold"] for p in self.prompts],
                         ["60.19", "60.19", "60.70"])
        self.assertEqual(read(run / "run_summary.json")["final_best"]["score"], "60.20")
        self.assertEqual(read(run / "run_summary.json")["accepted_policies"], 1)

    def test_ctrl_c_preserves_accepted_candidate(self):
        self.fixtures([1, 2, 3], [(1, "62.00", "61.00"), (2, KeyboardInterrupt(), None)])
        run = self.run_optimizer(3)
        summary = read(run / "run_summary.json")
        self.assertEqual(summary["stop_reason"], "interrupted_by_user")
        self.assertEqual(summary["final_best"]["score"], "61.00")
        self.assertEqual(summary["attempted_iterations"], 2)
        self.assertEqual(summary["completed_iterations"], 1)
        self.assertEqual(read(run / "attempt-001/feedback.json")["status"], "accepted")
        self.assertEqual(read(run / "attempt-002/feedback.json")["evaluation_status"], "interrupted")


if __name__ == "__main__":
    unittest.main(verbosity=2)
