import os
import re
import sys
import json
import shutil
import tempfile
import subprocess
from pathlib import Path
import cadquery as cq


def extract_python_code(llm_output: str) -> str:
    """从大模型回复中提取 Python 代码块；如果没有 markdown 围栏则原样返回。"""
    pattern = r"```(?:python)?\s*\n(.*?)```"
    matches = re.findall(pattern, llm_output, re.DOTALL | re.IGNORECASE)
    if matches:
        return matches[0].strip()
    return llm_output.strip()


def evaluate_code(
    llm_output: str,
    ground_truth: dict,
    save_step_to: str | None = None,
    timeout_sec: int = 20,
) -> dict:
    """
    对模型生成的 CadQuery 代码进行 L1 / L2 / L3 确定性评测。
    返回结构化结果字典，其中 `feedback` 字段可直接回传给 LLM 用于自修复。
    """
    result = {
        "l1_exec_pass": False,
        "l2_geom_valid": False,
        "l3_dim_pass": False,
        "overall_pass": False,
        "pred_bbox_sorted_mm": None,
        "pred_volume_mm3": None,
        "bbox_max_err_pct": None,
        "volume_err_pct": None,
        "feedback": "",
    }

    code = extract_python_code(llm_output)
    if not code:
        result["feedback"] = "Execution Failed: No Python code found in your response."
        return result

    with tempfile.TemporaryDirectory() as tmpdir:
        script_path = Path(tmpdir) / "gen_part.py"
        step_path = Path(tmpdir) / "output.step"
        script_path.write_text(code, encoding="utf-8")

        # ---------------- L1: 隔离执行检查 ----------------
        try:
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=tmpdir,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired:
            result["feedback"] = (
                f"Execution Failed (Timeout): Script exceeded {timeout_sec}s. "
                "Simplify the geometry operations and avoid infinite loops."
            )
            return result

        if proc.returncode != 0:
            err_lines = proc.stderr.strip().splitlines()
            short_err = "\n".join(err_lines[-8:]) if err_lines else "Unknown runtime error."
            result["feedback"] = (
                f"Execution Failed (Python Error):\n{short_err}\n"
                "Please fix the code and ensure it runs without errors."
            )
            return result

        if not step_path.exists() or step_path.stat().st_size == 0:
            result["feedback"] = (
                "Execution Failed: Script ran without error, but 'output.step' was not created. "
                "Make sure to export the final solid using: cq.exporters.export(result, 'output.step')."
            )
            return result

        result["l1_exec_pass"] = True

        # 如果指定了保存路径，把生成的 .step 复制出来留档
        if save_step_to:
            os.makedirs(os.path.dirname(save_step_to), exist_ok=True)
            shutil.copy2(step_path, save_step_to)

        # ---------------- L2: 几何合法性检查 ----------------
        try:
            imported = cq.importers.importStep(str(step_path))
            solids = imported.solids().vals()
        except Exception as e:
            result["feedback"] = f"Geometry Check Failed: Could not parse 'output.step' ({e})."
            return result

        num_solids = len(solids)
        if num_solids == 0:
            result["feedback"] = "Geometry Check Failed: 'output.step' contains 0 solids."
            return result

        if ground_truth.get("must_be_single_solid", True) and num_solids != 1:
            result["feedback"] = (
                f"Geometry Check Failed: Expected 1 single solid, but found {num_solids} separate solids. "
                "Use .union() or keep features connected so they merge into one body."
            )
            return result

        solid = solids[0]
        if not solid.isValid():
            result["feedback"] = (
                "Geometry Check Failed: The generated solid is topologically invalid (e.g., self-intersecting "
                "or unclosed shell). Check fillet/chamfer radii and boolean operations."
            )
            return result

        result["l2_geom_valid"] = True

        # ---------------- L3: 尺寸与体积精度检查 ----------------
        bb = solid.BoundingBox()
        pred_bbox = sorted([round(bb.xlen, 3), round(bb.ylen, 3), round(bb.zlen, 3)])
        pred_vol = round(solid.Volume(), 3)

        gt_bbox = ground_truth["bbox_sorted_mm"]
        gt_vol = ground_truth["volume_mm3"]
        bbox_tol = ground_truth.get("bbox_tol_pct", 0.02)
        vol_tol = ground_truth.get("volume_tol_pct", 0.02)

        bbox_errs = [
            abs(p - g) / max(g, 1e-6) for p, g in zip(pred_bbox, gt_bbox)
        ]
        max_bbox_err = max(bbox_errs)
        vol_err = abs(pred_vol - gt_vol) / max(gt_vol, 1e-6)

        result["pred_bbox_sorted_mm"] = pred_bbox
        result["pred_volume_mm3"] = pred_vol
        result["bbox_max_err_pct"] = round(max_bbox_err * 100, 2)
        result["volume_err_pct"] = round(vol_err * 100, 2)

        errors = []
        if max_bbox_err > bbox_tol:
            errors.append(
                f"Bounding box mismatch: got sorted dimensions {pred_bbox} mm, "
                f"expected {gt_bbox} mm (max error {result['bbox_max_err_pct']}% > {bbox_tol*100:.0f}%)."
            )
        if vol_err > vol_tol:
            errors.append(
                f"Volume mismatch: got {pred_vol:.1f} mm^3, "
                f"expected {gt_vol:.1f} mm^3 (error {result['volume_err_pct']}% > {vol_tol*100:.0f}%)."
            )

        if errors:
            result["feedback"] = (
                "Dimensional Check Failed:\n- " + "\n- ".join(errors) +
                "\nRe-check all dimensions, hole diameters, wall thicknesses, and coordinate offsets."
            )
            return result

        result["l3_dim_pass"] = True
        result["overall_pass"] = True
        result["feedback"] = "PASS: All execution, geometry, and dimensional checks succeeded."
        return result


# ==================== 本地自检测试 ====================
if __name__ == "__main__":
    with open("tasks.json", "r", encoding="utf-8") as f:
        tasks = json.load(f)

    t0 = tasks[0]  # easy_01_hollow_cylinder
    print(f"Testing evaluator on task: {t0['task_id']}\n")

    # 1. 测试正确代码
    good_code = """```python
import cadquery as cq
result = cq.Workplane("XY").circle(25).circle(15).extrude(20).faces(">Z").edges().chamfer(2)
cq.exporters.export(result, "output.step")
```"""
    print("[Case 1: Good Code]")
    print(json.dumps(evaluate_code(good_code, t0["ground_truth"]), indent=2))

    # 2. 测试尺寸写错的代码（高度写成了 30 而不是 20）
    wrong_dim_code = """```python
import cadquery as cq
result = cq.Workplane("XY").circle(25).circle(15).extrude(30).faces(">Z").edges().chamfer(2)
cq.exporters.export(result, "output.step")
```"""
    print("\n[Case 2: Wrong Dimensions]")
    print(json.dumps(evaluate_code(wrong_dim_code, t0["ground_truth"]), indent=2))

    # 3. 测试语法/运行报错的代码（倒角半径过大导致内核崩溃）
    crash_code = """```python
import cadquery as cq
result = cq.Workplane("XY").circle(25).circle(15).extrude(20).faces(">Z").edges().chamfer(99)
cq.exporters.export(result, "output.step")
```"""
    print("\n[Case 3: Runtime Crash]")
    print(json.dumps(evaluate_code(crash_code, t0["ground_truth"]), indent=2))