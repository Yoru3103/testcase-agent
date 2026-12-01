#!/usr/bin/env python3
"""Run frozen fixtures against a live model or the real Docker static checker."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from testcase_agent.review.models import ReviewRequest
from testcase_agent.review.runner import run_review


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["static", "live", "hybrid"], required=True)
    parser.add_argument("--model-profile")
    parser.add_argument("--analysis-config", default="config/review/analysis-generic32.json")
    parser.add_argument("--output-root", type=Path, default=Path("output/review-evaluation"))
    args = parser.parse_args()
    dataset = Path(__file__).resolve().parents[1] / "tests/review/eval_fixtures"
    labels = json.loads((dataset / "labels.json").read_text())
    output = args.output_root.resolve()
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    matched = total_expected = clean_files = flagged_clean = total_predictions = false_predictions = total_tool_supported = 0
    started = time.monotonic()
    use_static = args.backend in {"static", "hybrid"}
    for case in labels["cases"]:
        begin = time.monotonic()
        request = ReviewRequest(
            source_root=str(dataset), paths=[case["path"]],
            model_profile=args.model_profile if args.backend != "static" else None,
            analysis_config=str(Path(args.analysis_config).resolve()) if use_static else None,
            static_only=args.backend == "static", static_check="required" if use_static else "off",
        )
        report, directory = run_review(request, output)
        if args.backend == "static":
            predictions = [{"start": item.line, "end": item.line, "rule": item.rule_id}
                           for tool in report.coverage.tools_executed for item in tool.diagnostics
                           if item.file_path == case["path"] and item.line is not None
                           and item.severity in {"error", "warning", "portability", "performance"}]
        else:
            predictions = [{"start": item.line_start, "end": item.line_end, "rule": item.rule_id}
                           for item in report.findings]
        tool_diagnostics_count = sum(len(tool.diagnostics) for tool in report.coverage.tools_executed)
        tool_supported_count = sum(1 for item in report.findings if item.evidence_status == "tool_supported")
        total_tool_supported += tool_supported_count
        expected = case["expected"]
        used = set()
        local_matches = 0
        if case["kind"] != "needs_context":
            total_expected += len(expected)
            for prediction in predictions:
                found = next((index for index, truth in enumerate(expected)
                              if index not in used and prediction["start"] <= truth["end"]
                              and prediction["end"] >= truth["start"]
                              and (args.backend != "static" or prediction["rule"] in truth["static_rule_ids"])), None)
                if found is not None:
                    used.add(found)
                    local_matches += 1
                else:
                    false_predictions += 1
            matched += local_matches
            total_predictions += len(predictions)
            if case["kind"] == "clean":
                clean_files += 1
                flagged_clean += bool(predictions)
        rows.append({"path": case["path"], "kind": case["kind"], "run_status": report.run_status,
                     "predictions": predictions, "matched_expected": local_matches,
                     "duration_sec": round(time.monotonic() - begin, 3),
                     "report": str((directory / "report.json").relative_to(output)),
                     "model_calls": report.usage["model_calls"],
                     "format_retries": report.usage["format_retries"],
                     "failed_units": len(report.coverage.failed_units),
                     "reported_usage": report.usage["reported_usage"],
                     "tool_diagnostics_count": tool_diagnostics_count,
                     "tool_supported_findings": tool_supported_count,
                     "needs_verification_count": len(report.findings)})
    result = {
        "dataset_version": labels["dataset_version"], "backend": args.backend,
        "benchmark_scope": "tiny frozen smoke fixtures; not production SDK accuracy",
        "metrics": {"expected_defects": total_expected, "matched_defects": matched,
                    "range_and_label_recall": matched / total_expected if total_expected else None,
                    "clean_files": clean_files, "flagged_clean_files": flagged_clean,
                    "clean_file_false_positive_rate": flagged_clean / clean_files if clean_files else None,
                    "scored_predictions": total_predictions, "unmatched_predictions": false_predictions,
                    "range_match_precision": matched / total_predictions if total_predictions else None,
                    "tool_supported_findings": total_tool_supported,
                    "failed_runs": sum(row["run_status"] == "failed" for row in rows),
                    "partial_runs": sum(row["run_status"] == "partial" for row in rows),
                    "duration_sec": round(time.monotonic() - started, 3)},
        "not_automatically_scored": ["semantic validity of model findings", "appropriateness of needs_verification", "context-dependent cases"],
        "cases": rows,
    }
    file = output / f"baseline-{args.backend}.json"
    file.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"baseline": str(file), "metrics": result["metrics"]}, ensure_ascii=False, indent=2))
    return 1 if result["metrics"]["failed_runs"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
