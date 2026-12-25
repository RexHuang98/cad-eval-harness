"""用当前验证器对已保存的模型输出重新评分，不调用任何 API。

用法: python rescore.py [输入报告] [输出报告]

注意：原始运行在旧验证器判定 PASS 时就停止了。如果新验证器推翻了那次 PASS，
剩余轮次从未运行过，因此该题的 Pass@K 未知（pass_at_k = null），不能算作失败。
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from evaluator import evaluate_code

MAX_TURNS = 3


def rescore(src: Path, dst: Path) -> None:
    tasks = json.loads(Path("tasks.json").read_text(encoding="utf-8"))
    gts = {t["task_id"]: t["ground_truth"] for t in tasks}
    records = json.loads(src.read_text(encoding="utf-8"))

    with ProcessPoolExecutor(max_workers=4) as pool:
        futures = [
            [pool.submit(evaluate_code, h["llm_output"], gts[r["task_id"]]) for h in r["history"]]
            for r in records
        ]
        for record, turn_futures in zip(records, futures):
            old_pass = [h["eval"]["overall_pass"] for h in record["history"]]
            for h, fut in zip(record["history"], turn_futures):
                h["eval"] = fut.result()
            new_pass = [h["eval"]["overall_pass"] for h in record["history"]]

            record["pass_at_1"] = new_pass[0]
            if any(new_pass):
                record["pass_at_k"] = True
            elif len(new_pass) < MAX_TURNS:
                record["pass_at_k"] = None
            else:
                record["pass_at_k"] = False

            print(f"{record['task_id']:26s} old={old_pass} new={new_pass} pass_at_k={record['pass_at_k']}")
            if old_pass != new_pass:
                print("    " + record["history"][-1]["eval"]["feedback"].replace("\n", "\n    "))

    dst.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")

    total = len(records)
    p1 = sum(r["pass_at_1"] for r in records)
    pk = sum(r["pass_at_k"] is True for r in records)
    unknown = sum(r["pass_at_k"] is None for r in records)
    print(f"\nPass@1: {p1}/{total}")
    print(f"Pass@{MAX_TURNS}: at least {pk}/{total}, {unknown} task(s) unknown (loop stopped early)")
    print(f"Saved to {dst}")


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results/eval_report.json")
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name(src.stem + "_rescored.json")
    rescore(src, dst)
