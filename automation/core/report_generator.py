"""Write live and final reports inside the current experiment directory only."""
import csv
from decimal import Decimal
from .policy_registry import save


def clean(value):
    return str(value if value is not None else "").replace("|", "/").replace("\n", " ")


def score_of(policy):
    return Decimal(str(policy["score"]))


def row(record):
    parent = record.get("parent") or {}
    after = record.get("best_after") or {}
    return {
        "iteration": record.get("iteration"),
        "policy": record.get("name", "No policy generated"),
        "model": record.get("model", ""),
        "status": record.get("status", ""),
        "evaluation_status": record.get("evaluation_status", ""),
        "previous_best": record.get("target_score", parent.get("score", "")),
        "acceptance_threshold": record.get("acceptance_threshold", ""),
        "initial_score": record.get("initial_score", ""),
        "confirmation_score": record.get("confirmation_score", ""),
        "final_score": record.get("score", ""),
        "score_difference": record.get("score_difference", ""),
        "best_after": after.get("score", ""),
        "reason": record.get("reason", ""),
        "archive_path": record.get("archive_path", ""),
    }


def report(out, best, records, *, final_best=None, planned_iterations=None,
           stop_reason="completed"):
    """'best' is the starting snapshot, retained for the whole experiment.

    Optional keywords keep calls using the previous report interface valid.
    """
    accepted = [
        item for item in records
        if item.get("status") == "accepted" and item.get("score") is not None
    ]
    best_new = max(accepted, key=score_of, default=None)
    if final_best is None:
        final_best = best
        if best_new is not None and score_of(best_new) > score_of(best):
            final_best = {
                "source": "ai", "name": best_new["name"], "score": best_new["score"],
                "archive_path": best_new.get("archive_path", ""),
            }

    rows = [row(record) for record in records]
    generated = [r for r in records if r.get("hash")]
    failed = [r for r in records if r.get("status") == "generation_failed"]
    interrupted = [
        r for r in records if r.get("evaluation_status") == "interrupted"
        or r.get("status") == "interrupted"
    ]
    improvement = score_of(final_best) - score_of(best)
    run_summary = {
        "run_id": out.name,
        "planned_iterations": planned_iterations,
        "attempted_iterations": len(records),
        "completed_iterations": len(records) - len(interrupted),
        "generated_policies": len(generated),
        "accepted_policies": len(accepted),
        "rejected_policies": sum(r.get("status") == "rejected" for r in records),
        "generation_failures": len(failed),
        "interrupted_iterations": len(interrupted),
        "stop_reason": stop_reason,
        "starting_best": best,
        "final_best": final_best,
        "score_gain": str(improvement),
        "best_new_policy": ({
            "name": best_new["name"], "score": best_new["score"],
            "iteration": best_new.get("iteration"),
            "archive_path": best_new.get("archive_path"),
        } if best_new is not None else None),
    }
    save(out / "run_summary.json", run_summary)

    columns = (
        "iteration", "policy", "model", "status", "evaluation_status",
        "previous_best", "acceptance_threshold", "initial_score",
        "confirmation_score", "final_score", "score_difference", "best_after",
        "reason", "archive_path",
    )
    csv_tmp = out / "iterations.csv.tmp"
    with csv_tmp.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    csv_tmp.replace(out / "iterations.csv")

    lines = [
        "# Optimization report", "",
        f"- Starting best: {best['name']} — {best['score']}/100",
        f"- Final global best: {final_best['name']} — {final_best['score']}/100",
        f"- Global best source: {final_best.get('archive_path', final_best.get('branch', ''))}",
        f"- Improvement: {improvement:+f} score points",
        f"- Iterations attempted: {len(records)} / {planned_iterations if planned_iterations is not None else 'not specified'}",
        f"- Policies generated: {len(generated)}; accepted: {len(accepted)}; generation failures: {len(failed)}",
        f"- Completion status: {stop_reason}",
    ]
    if best_new:
        lines.append(f"- Best newly accepted policy: iteration {best_new.get('iteration')}, {best_new['name']} ({best_new['score']}/100)")
    else:
        lines.append("- No new accepted policy; the existing best was preserved.")
    lines += [
        "", "## Iteration history", "",
        "| Iteration | Policy | Model | Status | Target | Initial | Confirmation | Final | Best after | Reason |",
        "|---:|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for item in rows:
        lines.append("| " + " | ".join(clean(item[key]) for key in (
            "iteration", "policy", "model", "status", "previous_best",
            "initial_score", "confirmation_score", "final_score", "best_after", "reason",
        )) + " |")

    for record in records:
        lines += ["", f"## Attempt {record.get('iteration')}: {record.get('name', 'No policy generated')}"]
        for key in (
            "archive_path", "target_score", "acceptance_threshold", "score_difference",
            "evaluation_status", "reason", "rationale", "algorithm_family",
            "functional_changes", "optimization_targets", "expected_improvements",
            "correctness_argument", "potential_tradeoffs", "equivalent_to",
        ):
            if record.get(key) is not None and record.get(key) != "":
                lines += ["", f"**{key}:** {record[key]}"]
        for label, key in (("Initial", "performance"), ("Confirmation", "confirmation_performance")):
            data = record.get(key) or {}
            if data:
                lines += ["", f"### {label} evaluation", "",
                          "| Criterion | Ratio | Points | Maximum |", "|---|---|---|---|"]
                for criterion, values in data.get("criteria", {}).items():
                    lines.append("| " + " | ".join(clean(value) for value in (
                        criterion, values.get("ratio"), values.get("points"), values.get("maximum"),
                    )) + " |")
                lines += ["", "| Workload | Speedup | Change % | Worst writer ticks |", "|---|---|---|---|"]
                for values in data.get("cases", []):
                    lines.append("| " + " | ".join(clean(values.get(key, "")) for key in (
                        "case", "speedup", "improvement_pct", "modified_worst_writer_ticks",
                    )) + " |")
    lines += ["", "Scores are measured, not Gemini estimates. When confirmation is required, "
              "accepted scores use the smaller of the initial and confirmation scores. "
              "A missing final score means the candidate did not complete a valid evaluation. "
              "Model rationale is not a correctness proof. Normalized fingerprints are not "
              "semantic equivalence proofs. Comparison against a historical threshold is "
              "not a controlled statistical comparison. Review code before promotion."]
    temp = out / "report.md.tmp"
    temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temp.replace(out / "report.md")
