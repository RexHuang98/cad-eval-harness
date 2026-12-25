"""多轮自修复评测：出题、验证、把诊断反馈给模型，最多 MAX_TURNS 轮，并汇总多次重复运行。

用法见 python run_harness.py --help 和 README。
"""
import argparse
import hashlib
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from evaluator import evaluate_code
from providers import MAX_OUTPUT_TOKENS, PROVIDERS, make_client, start_chat

MAX_TURNS = 3
MAX_PARALLEL_RUNS = 5


def retry_prompt(diagnostics: str, feedback: bool) -> str:
    """失败后的下一轮提示。对照组 (feedback=False) 只去掉诊断内容，其余文字完全相同。"""
    details = f"{diagnostics}\n\n" if feedback else ""
    return (
        f"Your previous CAD script failed automated verification:\n\n"
        f"{details}"
        f"Please fix the issue and output the complete, corrected Python script."
    )


@dataclass(frozen=True)
class RunConfig:
    feedback: bool = True
    prompt_file: str = "skill_prompt.md"
    split: str = "all"
    tasks: tuple[str, ...] = ()
    provider: str = "gemini"
    model: str = PROVIDERS["gemini"].default_model
    thinking: str | None = None  # None 表示用厂商的默认级别


def run_once(client, step_prefix: str = "", label: str = "", cfg: RunConfig = RunConfig()) -> list[dict]:
    """完整跑一遍选定的题目，返回每题的记录。"""
    system_prompt = Path(cfg.prompt_file).read_text(encoding="utf-8")
    tasks = json.loads(Path("tasks.json").read_text(encoding="utf-8"))
    tasks = [t for t in tasks if cfg.split in ("all", t["split"]) and (not cfg.tasks or t["task_id"] in cfg.tasks)]
    if not tasks:
        raise ValueError(f"No tasks match split={cfg.split!r}, tasks={cfg.tasks}")
    records = []

    for task in tasks:
        task_id = task["task_id"]

        # 为每道题开启独立多轮对话，方便把报错/诊断喂回给模型自修复
        chat = start_chat(client, cfg.provider, cfg.model, system_prompt, cfg.thinking)

        record = {
            "task_id": task_id,
            "difficulty": task["difficulty"],
            "pass_at_1": False,
            "pass_at_k": False,
            "turns_used": 0,
            "history": [],
        }
        current_prompt = task["prompt"]

        for turn in range(1, MAX_TURNS + 1):
            reply = chat.send(current_prompt)
            eval_res = evaluate_code(
                reply.text,
                task["ground_truth"],
                save_step_to=f"results/{step_prefix}{task_id}_turn{turn}.step",
            )

            status = "PASS" if eval_res["overall_pass"] else "FAIL"
            print(
                f"{label}{task_id} [Turn {turn}/{MAX_TURNS}] {status} | L1:{eval_res['l1_exec_pass']} "
                f"L2:{eval_res['l2_geom_valid']} L3:{eval_res['l3_dim_pass']}"
                f"{' | OUTPUT TRUNCATED' if reply.truncated else ''}",
                flush=True,
            )

            record["turns_used"] = turn
            record["history"].append({
                "turn": turn,
                "eval": eval_res,
                "llm_output": reply.text,
                "finish_reason": reply.finish_reason,
                "input_tokens": reply.input_tokens,
                "output_tokens": reply.output_tokens,
                "thinking_tokens": reply.thinking_tokens,
            })

            if eval_res["overall_pass"]:
                record["pass_at_1"] = turn == 1
                record["pass_at_k"] = True
                break

            # 失败：把确定性诊断反馈作为下一轮输入，触发自修复
            current_prompt = retry_prompt(eval_res["feedback"], cfg.feedback)

        records.append(record)

    return records


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def run_and_save(tag: str, i: int, cfg: RunConfig) -> list[dict]:
    """重复运行中的一次。跑完立即写盘，其他运行出错也不会丢失结果。"""
    try:
        records = run_once(make_client(cfg.provider), f"{tag}_run{i}_", f"[run {i}] ", cfg)
    except Exception as e:
        # SDK 的异常对象无法跨进程反序列化，直接抛出会变成 BrokenProcessPool，掩盖真正的原因并连累其他运行
        raise RuntimeError(f"{type(e).__name__}: {e}") from None
    write_json(Path(f"results/eval_report_{tag}_run{i}.json"), records)
    return records


def summarize(runs: dict[int, list[dict]], requested: int, cfg: RunConfig = RunConfig()) -> dict:
    """汇总多次运行：每次的通过数、平均值与范围，以及每道题的通过次数。"""
    p1 = [sum(r["pass_at_1"] for r in runs[i]) for i in sorted(runs)]
    pk = [sum(r["pass_at_k"] for r in runs[i]) for i in sorted(runs)]

    def stats(passes: list[int]) -> dict:
        return {
            "per_run": passes,
            "mean": round(sum(passes) / len(passes), 2),
            "min": min(passes),
            "max": max(passes),
        }

    tasks = {}
    for i in sorted(runs):
        for r in runs[i]:
            t = tasks.setdefault(r["task_id"], {"pass_at_1": 0, "pass_at_k": 0, "recovered": 0})
            t["pass_at_1"] += r["pass_at_1"]
            t["pass_at_k"] += r["pass_at_k"]
            t["recovered"] += r["pass_at_k"] and not r["pass_at_1"]

    records = [r for i in runs for r in runs[i]]
    turns = [h for r in records for h in r["history"]]
    spec = PROVIDERS[cfg.provider]

    return {
        "provider": cfg.provider,
        "model": cfg.model,
        "thinking": cfg.thinking or f"{spec.default_thinking} (default)",
        "temperature": spec.temperature,
        "max_turns": MAX_TURNS,
        "max_output_tokens": MAX_OUTPUT_TOKENS if spec.limit_param else None,
        "diagnostic_feedback": cfg.feedback,
        "split": cfg.split,
        "prompt_file": cfg.prompt_file,
        # 用来确认两组结果用的是不是同一份 prompt / 题目
        "skill_prompt_sha256": hashlib.sha256(Path(cfg.prompt_file).read_text(encoding="utf-8").encode()).hexdigest(),
        "tasks_sha256": hashlib.sha256(Path("tasks.json").read_text(encoding="utf-8").encode()).hexdigest(),
        "runs_requested": requested,
        "runs_completed": sorted(runs),
        "num_tasks": len(tasks),
        "pass_at_1": stats(p1),
        "pass_at_k": stats(pk),
        # 首轮失败的题里，后续轮次修好了几次：比较有无反馈时不受首轮波动影响
        "first_attempt_failures": sum(len(runs[i]) for i in runs) - sum(p1),
        "recovered": sum(t["recovered"] for t in tasks.values()),
        "avg_turns": round(len(turns) / len(records), 2),
        "api_calls": len(turns),
        "truncated_replies": sum(h["finish_reason"].lower() in ("length", "max_tokens") for h in turns),
        "tokens": {k: sum(h[f"{k}_tokens"] for h in turns) for k in ("input", "output", "thinking")},
        "tasks": tasks,
    }


def print_summary(s: dict) -> None:
    n, runs = s["num_tasks"], len(s["runs_completed"])
    print("\n" + "=" * 60)
    print(f"SUMMARY ({s['model']}, thinking: {s['thinking']}, {runs} run(s), diagnostic feedback: {'on' if s['diagnostic_feedback'] else 'OFF'})")
    for name, key in (("Pass@1", "pass_at_1"), (f"Pass@{s['max_turns']}", "pass_at_k")):
        v = s[key]
        print(f"  {name}: mean {v['mean']}/{n} ({v['mean'] / n * 100:.1f}%), "
              f"range {v['min']}-{v['max']}, per run {v['per_run']}")
    print(f"  Recovered after a failed first attempt: {s['recovered']}/{s['first_attempt_failures']}")
    t = s["tokens"]
    print(f"  {s['api_calls']} API calls, tokens: {t['input']:,} in, {t['output']:,} out ({t['thinking']:,} thinking)")
    if s["truncated_replies"]:
        print(f"  WARNING: {s['truncated_replies']} replies hit the output limit and count as failures")
    for task_id, t in s["tasks"].items():
        print(f"    {task_id:26s} Pass@1 {t['pass_at_1']}/{runs}   Pass@{s['max_turns']} {t['pass_at_k']}/{runs}")
    print("=" * 60)


def run_repeats(tag: str, repeats: int, cfg: RunConfig, parallel: int = MAX_PARALLEL_RUNS) -> None:
    runs, errors = {}, {}
    with ProcessPoolExecutor(max_workers=min(repeats, parallel)) as pool:
        futures = {pool.submit(run_and_save, tag, i, cfg): i for i in range(1, repeats + 1)}
        for fut in as_completed(futures):
            i = futures[fut]
            try:
                runs[i] = fut.result()
            except Exception as e:
                errors[i] = f"{type(e).__name__}: {e}"
                print(f"[run {i}] ABORTED: {errors[i]}", flush=True)

    if runs:
        summary = summarize(runs, repeats, cfg)
        path = Path(f"results/eval_report_{tag}_summary.json")
        write_json(path, summary)
        print_summary(summary)
        print(f"Saved to {path}")
    if errors:
        sys.exit(f"{len(errors)} of {repeats} runs aborted and are NOT in the summary: {sorted(errors)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the CAD benchmark with self-repair.")
    parser.add_argument("--provider", choices=list(PROVIDERS), default="gemini")
    parser.add_argument("--model", help="model name (default: the provider's entry in providers.py)")
    parser.add_argument("--thinking", metavar="LEVEL",
                        help="thinking level (default: whatever the provider uses); "
                             + "; ".join(f"{k}: {'/'.join(p.thinking_levels)}" for k, p in PROVIDERS.items()))
    parser.add_argument("--repeats", type=int, default=1, help="independent runs of the whole benchmark")
    parser.add_argument("--parallel", type=int, default=MAX_PARALLEL_RUNS,
                        help="how many repeats run at once; lower it if the account has tight rate limits")
    parser.add_argument("--no-feedback", action="store_true",
                        help="control: retry without telling the model what went wrong")
    parser.add_argument("--prompt-file", default="skill_prompt.md", help="system prompt to use")
    parser.add_argument("--split", choices=["all", "dev", "heldout"], default="all",
                        help="dev: tasks used to write the prompt; heldout: tasks it has never been tuned on")
    parser.add_argument("--tasks", nargs="+", default=[], metavar="TASK_ID", help="run only these tasks")
    parser.add_argument("--tag", help="name for the result files (default: built from the model and settings)")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    if args.parallel < 1:
        parser.error("--parallel must be at least 1")
    spec = PROVIDERS[args.provider]
    if args.thinking and args.thinking not in spec.thinking_levels:
        parser.error(f"--thinking for {args.provider} must be one of: {', '.join(spec.thinking_levels)}")

    cfg = RunConfig(not args.no_feedback, args.prompt_file, args.split, tuple(args.tasks),
                    args.provider, args.model or spec.default_model, args.thinking)

    os.makedirs("results", exist_ok=True)
    print(f"=== CAD Eval Harness | Model: {cfg.model} | Max Turns: {MAX_TURNS} | Repeats: {args.repeats} ===\n")

    # 换了模型或思考级别时，默认文件名要能区分，避免覆盖其他模型的结果
    variant = "_".join(filter(None, [
        re.sub(r"[^\w.-]+", "-", cfg.model) if args.model or args.thinking or args.provider != "gemini" else "",
        cfg.thinking,
    ]))
    if args.repeats > 1 or args.tag or args.no_feedback or variant:
        kind = "no_feedback" if args.no_feedback else ("" if variant else "repeat")
        tag = args.tag or "_".join(filter(None, [variant, kind]))
        run_repeats(tag, args.repeats, cfg, args.parallel)
    else:
        records = run_once(make_client(cfg.provider), cfg=cfg)
        write_json(Path("results/eval_report.json"), records)
        print_summary(summarize({1: records}, 1, cfg))
        print("Detailed logs saved to: results/eval_report.json")


if __name__ == "__main__":
    main()
