"""Compare paired offline experiment records, never launch Codex."""
import argparse
import json
from pathlib import Path

MATCH = ("task_id", "fixture_sha256", "model", "reasoning_effort",
         "codex_version", "cache_policy", "repeat")
COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens",
            "uncached_input_tokens", "total_tokens", "reasoning_output_tokens")


def index(records):
    result = {}
    for row in records:
        key = tuple(row[k] for k in MATCH)
        if key in result:
            raise ValueError("Duplicate experiment pair")
        if type(row["passed"]) is not bool:
            raise ValueError("Explicit task assessment required")
        for field in COUNTERS:
            value = row["usage"][field]
            if field == "reasoning_output_tokens" and value is None:
                continue
            if type(value) is not int or value < 0:
                raise ValueError("Invalid token count")
        u = row["usage"]
        if (u["total_tokens"] != u["input_tokens"] + u["output_tokens"]
                or u["uncached_input_tokens"] != u["input_tokens"] - u["cached_input_tokens"]):
            raise ValueError("Inconsistent token counts")
        if (u["reasoning_output_tokens"] is not None
                and u["reasoning_output_tokens"] > u["output_tokens"]):
            raise ValueError("Reasoning tokens exceed output tokens")
        result[key] = row
    return result


def compare(baseline, candidate):
    a, b = index(baseline), index(candidate)
    if not a or a.keys() != b.keys():
        raise ValueError("Require identical nonempty paired task sets")
    pairs = [(a[k], b[k]) for k in a]
    both = [(x, y) for x, y in pairs if x["passed"] and y["passed"]]
    lost = sum(x["passed"] and not y["passed"] for x, y in pairs)
    gained = sum(not x["passed"] and y["passed"] for x, y in pairs)
    def totals(rows):
        return {k: (sum(r["usage"][k] for r in rows)
                    if all(r["usage"][k] is not None for r in rows) else None)
                for k in COUNTERS}
    all_a, all_b = totals(a.values()), totals(b.values())
    matched_a, matched_b = totals([x for x, y in both]), totals([y for x, y in both])
    def pct(x, y):
        return round(100 * (x-y)/x, 2) if x else None
    return dict(schema_version=1, pairs=len(pairs), both_passed=len(both),
                baseline_passed=sum(x["passed"] for x in a.values()),
                candidate_passed=sum(x["passed"] for x in b.values()),
                regressions=lost, improvements=gained,
                all_tokens={"baseline": all_a, "candidate": all_b},
                matched_success_tokens={"baseline": matched_a, "candidate": matched_b},
                matched_success_savings_pct=pct(matched_a["total_tokens"], matched_b["total_tokens"]),
                quality_gate_passed=lost == 0 and bool(both))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        report = compare(json.loads(args.baseline.read_text(encoding="utf-8-sig")),
                         json.loads(args.candidate.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(1, "Invalid or unmatched experiment records.\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
