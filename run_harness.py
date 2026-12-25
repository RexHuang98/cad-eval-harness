import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

from evaluator import evaluate_code

MODEL_NAME = "gemini-3.5-flash-lite"
MAX_TURNS = 3
MAX_PARALLEL_RUNS = 5


def make_client() -> genai.Client:
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY in .env file!")
    # 并行运行时可能触发限流 (429)，由 SDK 做指数退避重试
    retry = types.HttpRetryOptions(attempts=8, initial_delay=2.0, max_delay=60.0)
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(retry_options=retry))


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
        chat = client.chats.create(
            model=MODEL_NAME,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.0,
            ),
        )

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
            llm_output = chat.send_message(current_prompt).text or ""
            eval_res = evaluate_code(
                llm_output,
                task["ground_truth"],
                save_step_to=f"results/{step_prefix}{task_id}_turn{turn}.step",
            )

            status = "PASS" if eval_res["overall_pass"] else "FAIL"
            print(
                f"{label}{task_id} [Turn {turn}/{MAX_TURNS}] {status} | L1:{eval_res['l1_exec_pass']} "
                f"L2:{eval_res['l2_geom_valid']} L3:{eval_res['l3_dim_pass']}",
                flush=True,
            )

            record["turns_used"] = turn
            record["history"].append({"turn": turn, "eval": eval_res, "llm_output": llm_output})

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
    records = run_once(make_client(), f"{tag}_run{i}_", f"[run {i}] ", cfg)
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

    return {
        "model": MODEL_NAME,
        "max_turns": MAX_TURNS,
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
        "tasks": tasks,
    }


def print_summary(s: dict) -> None:
    n, runs = s["num_tasks"], len(s["runs_completed"])
    print("\n" + "=" * 60)
    print(f"SUMMARY ({s['model']}, {runs} run(s), diagnostic feedback: {'on' if s['diagnostic_feedback'] else 'OFF'})")
    for name, key in (("Pass@1", "pass_at_1"), (f"Pass@{s['max_turns']}", "pass_at_k")):
        v = s[key]
        print(f"  {name}: mean {v['mean']}/{n} ({v['mean'] / n * 100:.1f}%), "
              f"range {v['min']}-{v['max']}, per run {v['per_run']}")
    print(f"  Recovered after a failed first attempt: {s['recovered']}/{s['first_attempt_failures']}")
    for task_id, t in s["tasks"].items():
        print(f"    {task_id:26s} Pass@1 {t['pass_at_1']}/{runs}   Pass@{s['max_turns']} {t['pass_at_k']}/{runs}")
    print("=" * 60)


def run_repeats(tag: str, repeats: int, cfg: RunConfig) -> None:
    runs, errors = {}, {}
    with ProcessPoolExecutor(max_workers=min(repeats, MAX_PARALLEL_RUNS)) as pool:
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
    parser.add_argument("--repeats", type=int, default=1, help="independent runs of the whole benchmark")
    parser.add_argument("--no-feedback", action="store_true",
                        help="control: retry without telling the model what went wrong")
    parser.add_argument("--prompt-file", default="skill_prompt.md", help="system prompt to use")
    parser.add_argument("--split", choices=["all", "dev", "heldout"], default="all",
                        help="dev: tasks used to write the prompt; heldout: tasks it has never been tuned on")
    parser.add_argument("--tasks", nargs="+", default=[], metavar="TASK_ID", help="run only these tasks")
    parser.add_argument("--tag", help="name for the result files (default: 'repeat' or 'no_feedback')")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")

    cfg = RunConfig(not args.no_feedback, args.prompt_file, args.split, tuple(args.tasks))

    os.makedirs("results", exist_ok=True)
    print(f"=== CAD Eval Harness | Model: {MODEL_NAME} | Max Turns: {MAX_TURNS} | Repeats: {args.repeats} ===\n")

    if args.repeats > 1 or args.tag or args.no_feedback:
        tag = args.tag or ("no_feedback" if args.no_feedback else "repeat")
        run_repeats(tag, args.repeats, cfg)
    else:
        records = run_once(make_client(), cfg=cfg)
        write_json(Path("results/eval_report.json"), records)
        print_summary(summarize({1: records}, 1, cfg))
        print("Detailed logs saved to: results/eval_report.json")


if __name__ == "__main__":
    main()
