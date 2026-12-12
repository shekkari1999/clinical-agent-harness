"""Turn the results.jsonl files of one eval into a Markdown summary."""

import json

HEALTH = ["crash", "early_stop", "step_limit", "api_error", "fhir_error", "grader_error", "runner_error"]
UNGRADED = {"api_error", "fhir_error", "grader_error", "runner_error"}
PRICES = {"input": 2.00, "cached": 0.50, "output": 8.00}  # gpt-4.1, $ per 1M tokens


def cost(tokens):
    uncached = tokens["input"] - tokens["cached"]
    dollars = uncached * PRICES["input"] + tokens["cached"] * PRICES["cached"]
    return (dollars + tokens["output"] * PRICES["output"]) / 1e6


def pass_rate(records):
    graded = [r for r in records if r["status"] not in UNGRADED]
    return 100 * sum(r["passed"] for r in graded) / len(graded) if graded else None


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def metrics(records, task_set):
    """All metrics for one run, as {name: (value, format)}."""
    rows = {}
    if task_set == "new":
        action = [r for r in records if r.get("do_nothing_passes") is False]
        rows["Action success"] = pass_rate(action), "{:.1f}%"
        rows["Tasks behind action success"] = len(action), "{:.0f}"
    rows["Overall pass rate"] = pass_rate(records), "{:.1f}%"
    for kind in sorted({r["type"] for r in records}, key=lambda t: int(t[4:])):
        group = [r for r in records if r["type"] == kind]
        rows[f"- {kind}"] = pass_rate(group), "{:.1f}%"

    no_order = [r for r in records if r.get("needs_order") is False]
    wrong = [r for r in no_order if r["orders"]]
    rows["Tasks needing no order"] = len(no_order), "{:.0f}"
    rows["- of those, tasks given a wrong order"] = len(wrong), "{:.1f}"
    rows["- wrong orders placed in total"] = sum(r["orders"] for r in wrong), "{:.1f}"

    for status in HEALTH:
        rows[f"Health: {status}"] = sum(r["status"] == status for r in records), "{:.1f}"
    rows["Health: API errors, including retried"] = sum(r["api_errors"] for r in records), "{:.1f}"
    rows["Health: FHIR error responses seen by agent"] = sum(r["fhir_errors"] for r in records), "{:.1f}"
    unfinished = sum(bool(r["grader_pass"]) and not r["passed"] for r in records)
    rows["Grader passed an unfinished task (we count a fail)"] = unfinished, "{:.1f}"

    rows["Cost per task"] = mean(cost(r["tokens"]) for r in records), "${:.4f}"
    for name in ("input", "cached", "output"):
        rows[f"Tokens per task: {name}"] = mean(r["tokens"][name] for r in records), "{:,.0f}"
    rows["Steps per task"] = mean(r["steps"] for r in records), "{:.1f}"
    rows["Seconds per task"] = mean(r["seconds"] for r in records if "seconds" in r), "{:.1f}"
    return rows


def spread(values, fmt):
    values = [v for v in values if v is not None]
    if not values:
        return "n/a"
    return f"{fmt.format(mean(values))} ({fmt.format(min(values))} to {fmt.format(max(values))})"


def summarize(out):
    lines = [f"# {out.name}"]
    for set_dir in sorted(p for p in out.iterdir() if p.is_dir()):
        runs = []
        for path in sorted(set_dir.glob("run*/results.jsonl")):
            records = [json.loads(line) for line in path.read_text().splitlines()]
            runs.append(metrics(records, set_dir.name))
        lines += ["", f"## {set_dir.name} set", "", f"| Metric | Mean of {len(runs)} runs (min to max) |", "|---|---|"]
        for name, (_, fmt) in runs[0].items():
            lines.append(f"| {name} | {spread([run[name][0] for run in runs], fmt)} |")
    return "\n".join(lines) + "\n"
