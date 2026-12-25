import os
import json
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types

from evaluator import evaluate_code

load_dotenv()

MODEL_NAME = "gemini-3.5-flash-lite"
MAX_TURNS = 3


def run_benchmark():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY in .env file!")

    client = genai.Client(api_key=api_key)
    system_prompt = Path("skill_prompt.md").read_text(encoding="utf-8")
    tasks = json.loads(Path("tasks.json").read_text(encoding="utf-8"))

    os.makedirs("results", exist_ok=True)
    all_logs = []

    print(f"=== Running CAD Eval Harness | Model: {MODEL_NAME} | Max Turns: {MAX_TURNS} ===\n")

    for task in tasks:
        task_id = task["task_id"]
        gt = task["ground_truth"]
        print(f">>> Task: {task_id} ({task['difficulty']})")

        # 为每道题开启独立多轮对话，方便把报错/诊断喂回给模型自修复
        chat = client.chats.create(
            model=MODEL_NAME,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.0,
            ),
        )

        task_record = {
            "task_id": task_id,
            "difficulty": task["difficulty"],
            "pass_at_1": False,
            "pass_at_k": False,
            "turns_used": 0,
            "history": [],
        }

        current_prompt = task["prompt"]

        for turn in range(1, MAX_TURNS + 1):
            print(f"  [Turn {turn}/{MAX_TURNS}] Calling Gemini...", end=" ", flush=True)
            response = chat.send_message(current_prompt)
            llm_output = response.text or ""

            step_save_path = f"results/{task_id}_turn{turn}.step"
            eval_res = evaluate_code(llm_output, gt, save_step_to=step_save_path)

            status = "PASS" if eval_res["overall_pass"] else "FAIL"
            print(
                f"{status} | L1:{eval_res['l1_exec_pass']} "
                f"L2:{eval_res['l2_geom_valid']} L3:{eval_res['l3_dim_pass']}"
            )

            task_record["turns_used"] = turn
            task_record["history"].append({
                "turn": turn,
                "eval": eval_res,
                "llm_output": llm_output,
            })

            if eval_res["overall_pass"]:
                if turn == 1:
                    task_record["pass_at_1"] = True
                task_record["pass_at_k"] = True
                break

            # 失败：把确定性诊断反馈作为下一轮输入，触发自修复
            print(f"    Feedback -> {eval_res['feedback'].splitlines()[0]}")
            current_prompt = (
                f"Your previous CAD script failed automated verification:\n\n"
                f"{eval_res['feedback']}\n\n"
                f"Please fix the issue and output the complete, corrected Python script."
            )

        all_logs.append(task_record)
        print()

    report_path = Path("results/eval_report.json")
    report_path.write_text(json.dumps(all_logs, indent=2, ensure_ascii=False), encoding="utf-8")

    total = len(all_logs)
    p1 = sum(1 for r in all_logs if r["pass_at_1"])
    pk = sum(1 for r in all_logs if r["pass_at_k"])

    print("=" * 60)
    print(f"SUMMARY ({MODEL_NAME})")
    print(f"  Pass@1 (Zero-shot + Skill):      {p1}/{total} ({p1/total*100:.1f}%)")
    print(f"  Pass@{MAX_TURNS} (With Harness Repair):    {pk}/{total} ({pk/total*100:.1f}%)")
    print("=" * 60)
    print(f"Detailed logs saved to: {report_path}")


if __name__ == "__main__":
    run_benchmark()