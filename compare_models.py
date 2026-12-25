"""把几组运行的汇总做成 Markdown 对比表，不调用任何 API。

用法: python compare_models.py TAG [TAG ...] [--out results/model_comparison.md]
TAG 对应 results/eval_report_{TAG}_summary.json。
"""
import argparse
import json
import sys
from pathlib import Path

# 这些设置不同的话，差异就不能归因于模型
MUST_MATCH = ("tasks_sha256", "skill_prompt_sha256", "max_turns", "diagnostic_feedback")


def load(tags: list[str]) -> list[dict]:
    summaries = []
    for tag in tags:
        s = json.loads(Path(f"results/eval_report_{tag}_summary.json").read_text(encoding="utf-8"))
        if "avg_turns" not in s:
            sys.exit(f"{tag}: summary predates multi-model support, re-run it")
        summaries.append(s)
    first = summaries[0]
    for tag, s in zip(tags[1:], summaries[1:]):
        diff = [k for k in MUST_MATCH if s[k] != first[k]]
        if set(s["tasks"]) != set(first["tasks"]):
            diff.append("tasks")
        if diff:
            sys.exit(f"{tag} is not comparable with {tags[0]}: different {', '.join(diff)}")
    return summaries


def table(header: list[str], rows: list[list[str]]) -> str:
    align = [":---"] + [":---:"] * (len(header) - 1)
    return "\n".join("| " + " | ".join(r) + " |" for r in [header, align, *rows])


def score(s: dict, key: str) -> str:
    v, n = s[key], s["num_tasks"]
    return f"{sum(v['per_run'])}/{n * len(v['per_run'])} ({v['mean'] / n * 100:.0f}%), {v['min']}-{v['max']} per run"


def render(summaries: list[dict]) -> str:
    k = summaries[0]["max_turns"]
    overview = []
    for s in summaries:
        runs = len(s["runs_completed"])
        # Pass@K 减 Pass@1，单位是百分点
        gain = (sum(s["pass_at_k"]["per_run"]) - sum(s["pass_at_1"]["per_run"])) / (runs * s["num_tasks"]) * 100
        overview.append([
            f"`{s['model']}`", s["thinking"], str(runs), score(s, "pass_at_1"), score(s, "pass_at_k"),
            f"+{gain:.0f} pp", f"{s['avg_turns']:.2f}",
            f"{s['tokens']['output'] / s['api_calls']:,.0f}", str(s["truncated_replies"]),
        ])
    per_task = [
        [f"`{t}`"] + [
            f"{s['tasks'][t]['pass_at_1']}/{len(s['runs_completed'])} → {s['tasks'][t]['pass_at_k']}/{len(s['runs_completed'])}"
            for s in summaries
        ]
        for t in summaries[0]["tasks"]
    ]
    return "\n\n".join([
        table(["Model", "Thinking", "Runs", "Pass@1", f"Pass@{k}", "Harness gain", "Avg turns",
               "Output tokens per call", "Truncated"], overview),
        f"Per task, Pass@1 → Pass@{k}:",
        table(["Task ID"] + [f"`{s['model']}` ({s['thinking']})" for s in summaries], per_task),
    ]) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Markdown table comparing saved runs.")
    parser.add_argument("tags", nargs="+", metavar="TAG")
    parser.add_argument("--out", default="results/model_comparison.md")
    args = parser.parse_args()
    text = render(load(args.tags))
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    print(f"Saved to {args.out}")


if __name__ == "__main__":
    main()
