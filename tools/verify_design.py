"""Read-only checks for the design package; synthetic fixtures are not detector results."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import re
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dependency-dir", type=Path)
    args = parser.parse_args()
    if args.dependency_dir:
        sys.path.insert(0, str(args.dependency_dir.resolve()))
    from jsonschema import Draft202012Validator, FormatChecker

    root = Path(__file__).resolve().parents[1]
    validators = {}
    examples = {}
    for name in ("chapter-task", "detection-record"):
        schema = json.loads((root / "schemas" / f"{name}.schema.json").read_text("utf-8"))
        Draft202012Validator.check_schema(schema)
        validators[name] = Draft202012Validator(schema, format_checker=FormatChecker())
        examples[name] = json.loads((root / "examples" / f"{name}.json").read_text("utf-8"))
        validators[name].validate(examples[name])

    # In-memory fixtures exercise constraints only. No report or result is created.
    synthetic = copy.deepcopy(examples["detection-record"])
    synthetic.update(
        status="completed", source_hash="a" * 64, submission_hash="a" * 64,
        provider="synthetic-test-only", coverage=1, goal_result="met",
        result={"numeric_score": 0, "score_unit": "percent", "displayed_score": "0%",
                "label": None, "interpretation_verified": True},
        raw_report={"path": "synthetic-not-a-real-report", "sha256": "b" * 64,
                    "provider_version": "synthetic", "adapter_version": "test-only"},
        completed_at="2026-10-26T00:00:00Z", note="Synthetic in-memory contract fixture only.",
    )
    validators["detection-record"].validate(synthetic)
    label_only = copy.deepcopy(synthetic)
    label_only.update(goal_result="indeterminate", result={
        "numeric_score": None, "score_unit": None, "displayed_score": None,
        "label": "synthetic-human-label", "interpretation_verified": True,
    })
    validators["detection-record"].validate(label_only)

    rejected = []

    def expect_rejected(name: str, data: dict, case: str) -> None:
        if not list(validators[name].iter_errors(data)):
            raise AssertionError(f"Invalid fixture accepted: {case}")
        rejected.append(case)

    bad = copy.deepcopy(examples["detection-record"])
    bad["goal_result"] = "met"
    expect_rejected("detection-record", bad, "unrun_cannot_pass")
    for field, value, case in (
        ("status", "failed", "failure_cannot_have_score"),
        ("raw_report", None, "completed_requires_report"),
        ("source_hash", None, "completed_requires_text_hash"),
        ("coverage", 0.5, "partial_coverage_cannot_pass_whole_document"),
        ("scope", "segments", "segments_cannot_claim_whole_document_zero"),
        ("status", "stale", "stale_report_cannot_pass"),
    ):
        bad = copy.deepcopy(synthetic)
        bad[field] = value
        expect_rejected("detection-record", bad, case)
    bad = copy.deepcopy(synthetic)
    bad["goal"] = "exact_numeric_zero"
    bad["result"]["numeric_score"] = 0.01
    expect_rejected("detection-record", bad, "rounded_display_not_exact_zero")
    bad = copy.deepcopy(label_only)
    bad["goal_result"] = "met"
    expect_rejected("detection-record", bad, "label_not_percentage")
    bad = copy.deepcopy(synthetic)
    bad["result"]["interpretation_verified"] = False
    expect_rejected("detection-record", bad, "unknown_score_semantics_cannot_pass")
    for field, case in (("model_profile", "ready_requires_model"), ("budget_amount", "ready_requires_budget")):
        bad = copy.deepcopy(examples["chapter-task"])
        bad["status"] = "ready"
        bad["generation"].update(model_profile="synthetic-test-only", budget_amount=1)
        bad["generation"][field] = None
        expect_rejected("chapter-task", bad, case)

    local_links = 0
    markdown_files = list(root.rglob("*.md"))
    for path in markdown_files:
        content = path.read_text("utf-8")
        if "\ufffd" in content:
            raise AssertionError(f"Replacement character in {path}")
        for target in re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", content):
            target = target.strip("<>")
            if target.startswith(("https://", "http://", "mailto:", "#")):
                continue
            target_path = target.split("#", 1)[0]
            if not (path.parent / target_path).resolve().exists():
                raise AssertionError(f"Missing local link: {path.name} -> {target}")
            local_links += 1
    print(json.dumps({
        "status": "passed", "schemas_valid": 2, "design_examples_valid": 2,
        "synthetic_positive_cases": 2, "negative_cases_rejected": len(rejected),
        "negative_cases": rejected, "markdown_files": len(markdown_files),
        "local_links_checked": local_links,
        "boundary": "File and contract validation only; no models, detectors or readers tested.",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
