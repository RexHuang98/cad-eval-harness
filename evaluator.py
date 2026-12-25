"""确定性验证器：在子进程里执行模型生成的 CadQuery 代码，再按 L1（执行）/ L2（拓扑）/ L3（几何）判定。

直接运行 python evaluator.py 会用已知的正确和错误零件做自检。
"""
import os
import re
import sys
import json
import shutil
import tempfile
import subprocess
from concurrent.futures import ProcessPoolExecutor
from itertools import permutations
from pathlib import Path
import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface


def extract_python_code(llm_output: str) -> str:
    """从大模型回复中提取 Python 代码块；如果没有 markdown 围栏则原样返回。"""
    pattern = r"```(?:python)?\s*\n(.*?)```"
    matches = re.findall(pattern, llm_output, re.DOTALL | re.IGNORECASE)
    if matches:
        return matches[0].strip()
    return llm_output.strip()


def count_faces(solid) -> int:
    """
    数面，相邻、同轴、同半径的圆柱面只算一个。
    用 extrude(..., both=True) 的刀具切孔时，孔壁会断成两个面，而 clean() 合并不了完整的圆柱面；
    不处理的话，几何完全正确的零件会因为建模方式不同而被误判。
    """
    faces = solid.Faces()
    cylinders = [
        (BRepAdaptor_Surface(f.wrapped).Cylinder(), f.Edges())
        for f in faces if f.geomType() == "CYLINDER"
    ]
    group = list(range(len(cylinders)))
    for i, (a, edges_a) in enumerate(cylinders):
        for j, (b, edges_b) in enumerate(cylinders[:i]):
            # IsCoaxial 要求方向也一致，而 both=True 切出的两半方向相反，所以正反都要比
            same_surface = abs(a.Radius() - b.Radius()) < 1e-6 and any(
                a.Axis().IsCoaxial(axis, 1e-6, 1e-6) for axis in (b.Axis(), b.Axis().Reversed())
            )
            if same_surface and any(e.isSame(f) for e in edges_a for f in edges_b):
                old, new = group[i], group[j]
                group = [new if g == old else g for g in group]
    return len(faces) - len(cylinders) + len(set(group))


def measure_solid(solid) -> dict:
    """
    测量实体的确定性几何指标。标准答案与模型输出必须共用此函数，保证口径一致。
    - 先 clean() 合并共面/共柱面碎片，避免建模方式不同造成面数差异。
    - com_offset_mm 是质心到包围盒中心的距离，各轴顺序与 bbox_sorted_mm 对应，
      取绝对值，因此对平移、90 度旋转和镜像都不敏感。
    - gyration_radii_mm 是绕三个主惯性轴的回转半径 sqrt(I/V)，与朝向无关。
      它能发现对称的位置错误（如孔的 PCD 写错），这类错误不改变体积、面数和质心。
    """
    solid = solid.clean()
    bb = solid.BoundingBox()
    com = solid.Center()
    volume = solid.Volume()
    moments = np.linalg.eigvalsh(np.array(cq.Shape.matrixOfInertia(solid)))
    axes = sorted([
        (round(bb.xlen, 3), round(abs(com.x - bb.center.x), 4)),
        (round(bb.ylen, 3), round(abs(com.y - bb.center.y), 4)),
        (round(bb.zlen, 3), round(abs(com.z - bb.center.z), 4)),
    ])
    return {
        "bbox_sorted_mm": [a[0] for a in axes],
        "volume_mm3": round(volume, 3),
        "num_faces": count_faces(solid),
        "com_offset_mm": [a[1] for a in axes],
        "gyration_radii_mm": [round(float(m / volume) ** 0.5, 4) for m in moments],
    }


def com_offset_error(pred: dict, gt: dict, bbox_tol: float) -> float | None:
    """
    质心偏移的最大误差 (mm)。包围盒有等长边时轴的对应关系不唯一，
    所以在所有尺寸匹配的轴排列中取最小误差；尺寸对不上时返回 None。
    """
    errs = []
    for perm in permutations(range(3)):
        dims_match = all(
            abs(pred["bbox_sorted_mm"][i] - g) <= bbox_tol * g
            for i, g in zip(perm, gt["bbox_sorted_mm"])
        )
        if dims_match:
            errs.append(max(
                abs(pred["com_offset_mm"][i] - g)
                for i, g in zip(perm, gt["com_offset_mm"])
            ))
    return min(errs) if errs else None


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
        "pred_num_faces": None,
        "pred_com_offset_mm": None,
        "com_err_mm": None,
        "pred_gyration_radii_mm": None,
        "gyration_err_mm": None,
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
            # 模型生成的代码不可信，不把 API key 等敏感环境变量传给它
            env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD", k, re.I)}
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=tmpdir,
                env=env,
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

        # OCCT 会把压扁的零体积实体（如旋转轴写错）也判为 valid，需单独拦截
        if solid.Volume() < 1e-6:
            result["feedback"] = (
                "Geometry Check Failed: The generated solid has zero volume (it is flat). "
                "Check the extrude direction, or the revolve axis: axis points are in local workplane coordinates."
            )
            return result

        result["l2_geom_valid"] = True

        # ---------------- L3: 尺寸、体积、面数、质心与惯性检查 ----------------
        pred = measure_solid(solid)
        pred_bbox = pred["bbox_sorted_mm"]
        pred_vol = pred["volume_mm3"]

        gt_bbox = ground_truth["bbox_sorted_mm"]
        gt_vol = ground_truth["volume_mm3"]
        gt_faces = ground_truth["num_faces"]
        bbox_tol = ground_truth["bbox_tol_pct"]
        vol_tol = ground_truth["volume_tol_pct"]
        com_tol = ground_truth["com_tol_mm"]
        gt_gyr = ground_truth["gyration_radii_mm"]
        gyr_tol = ground_truth["gyration_tol_mm"]

        bbox_errs = [
            abs(p - g) / max(g, 1e-6) for p, g in zip(pred_bbox, gt_bbox)
        ]
        max_bbox_err = max(bbox_errs)
        vol_err = abs(pred_vol - gt_vol) / max(gt_vol, 1e-6)
        com_err = com_offset_error(pred, ground_truth, bbox_tol)
        gyr_err = max(abs(p - g) for p, g in zip(pred["gyration_radii_mm"], gt_gyr))

        result["pred_bbox_sorted_mm"] = pred_bbox
        result["pred_volume_mm3"] = pred_vol
        result["bbox_max_err_pct"] = round(max_bbox_err * 100, 2)
        result["volume_err_pct"] = round(vol_err * 100, 2)
        result["pred_num_faces"] = pred["num_faces"]
        result["pred_com_offset_mm"] = pred["com_offset_mm"]
        result["com_err_mm"] = None if com_err is None else round(com_err, 4)
        result["pred_gyration_radii_mm"] = pred["gyration_radii_mm"]
        result["gyration_err_mm"] = round(gyr_err, 4)

        errors = []
        if max_bbox_err > bbox_tol:
            errors.append(
                f"Bounding box mismatch: got sorted dimensions {pred_bbox} mm, "
                f"expected {gt_bbox} mm (max error {result['bbox_max_err_pct']}% > {bbox_tol*100:g}%)."
            )
        if vol_err > vol_tol:
            errors.append(
                f"Volume mismatch: got {pred_vol:.1f} mm^3, "
                f"expected {gt_vol:.1f} mm^3 (error {result['volume_err_pct']}% > {vol_tol*100:g}%)."
            )
        if pred["num_faces"] != gt_faces:
            errors.append(
                f"Face count mismatch: got {pred['num_faces']} faces, expected {gt_faces}. "
                "Extra faces usually mean unrequested fillets/chamfers, holes that do not go all the way "
                "through, or cuts that hit the wrong place; missing faces mean a feature was never created."
            )
        if com_err is not None and com_err > com_tol:
            errors.append(
                f"Center of mass mismatch: for bounding box dimensions {pred_bbox} mm, its offset from the "
                f"bounding box center is {pred['com_offset_mm']} mm, expected {ground_truth['com_offset_mm']} mm. "
                "A feature is likely misplaced (wrong face or wrong local workplane origin)."
            )
        if gyr_err > gyr_tol:
            errors.append(
                f"Mass distribution mismatch: got radii of gyration {pred['gyration_radii_mm']} mm, "
                f"expected {gt_gyr} mm. If this is the only error, sizes are right but features are in the "
                "wrong position: check hole spacing, pitch circle diameter and pattern dimensions."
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
# (名称, task_id, 代码, 期望是否通过, 反馈中必须出现的文字)
SELF_TESTS = [
    ("good code", "easy_01_hollow_cylinder", """
result = cq.Workplane("XY").circle(25).circle(15).extrude(20).faces(">Z").edges().chamfer(2)
""", True, "PASS"),
    ("wrong height", "easy_01_hollow_cylinder", """
result = cq.Workplane("XY").circle(25).circle(15).extrude(30).faces(">Z").edges().chamfer(2)
""", False, "Bounding box mismatch"),
    ("runtime crash", "easy_01_hollow_cylinder", """
result = cq.Workplane("XY").circle(25).circle(15).extrude(20).faces(">Z").edges().chamfer(99)
""", False, "Execution Failed"),
    ("flat zero-volume solid", "medium_02_stepped_flange", """
result = cq.Workplane("XZ").rect(40, 8, centered=False).revolve(360, (0, 0, 0), (0, 0, 1))
""", False, "zero volume"),
    # 几何正确，但整体旋转并平移：必须仍然通过
    ("rotated and moved", "medium_01_l_bracket", """
r = cq.Workplane("XY").box(60, 40, 6, centered=(True, True, False))
r = r.union(cq.Workplane("XY").box(6, 40, 50, centered=(True, True, False)).translate((27, 0, 0)))
r = r.cut(cq.Workplane("XY").pushPoints([(-10, 10), (-10, -10)]).circle(2.5).extrude(10))
r = r.cut(cq.Workplane("YZ").center(0, 30).circle(8).extrude(40))
result = r.rotate((0, 0, 0), (1, 0, 0), 90).translate((5, -7, 11))
""", True, "PASS"),
    # 以下是旧版验证器 (2% 体积容差) 放过的真实错误
    ("unrequested fillet", "easy_02_mounting_plate", """
r = cq.Workplane("XY").box(80, 50, 8).faces(">Z").workplane().hole(20)
r = r.faces(">Z").workplane().rect(60, 30, forConstruction=True).vertices().hole(6)
result = r.edges("|Z").fillet(1.0)
""", False, "Face count mismatch"),
    ("half-depth holes", "easy_02_mounting_plate", """
r = cq.Workplane("XY").box(80, 50, 8).faces(">Z").workplane().hole(20)
result = r.faces(">Z").workplane().rect(60, 30, forConstruction=True).vertices().hole(6, 4)
""", False, "Volume mismatch"),
    ("base hole hits wall edge, same volume", "hard_01_u_clevis", """
r = cq.Workplane("XY").box(50, 30, 10, centered=(True, True, False))
for x in (-21, 21):
    r = r.union(cq.Workplane("XY").box(8, 30, 40, centered=(True, True, False)).translate((x, 0, 0)))
r = r.cut(cq.Workplane("YZ").workplane(offset=-30).center(0, 28).circle(5).extrude(60))
result = r.cut(cq.Workplane("XY").center(-25, 0).circle(3).extrude(20))
""", False, "Center of mass mismatch"),
    ("cable hole on wrong wall", "hard_02_sensor_enclosure", """
r = cq.Workplane("XY").box(70, 50, 30, centered=(True, True, False))
r = r.cut(cq.Workplane("XY").workplane(offset=4).box(62, 42, 30, centered=(True, True, False)))
result = r.cut(cq.Workplane("XZ").workplane(offset=15).center(0, 15).circle(6).extrude(30))
""", False, "Center of mass mismatch"),
    # 对称的位置错误：体积、面数、质心全部正确，只有惯性检查能发现
    ("bolt circle PCD 50 instead of 60", "medium_02_stepped_flange", """
r = cq.Workplane("XY").circle(40).extrude(8).union(cq.Workplane("XY").circle(20).extrude(24))
r = r.cut(cq.Workplane("XY").circle(10).extrude(24))
result = r.cut(cq.Workplane("XY").polarArray(25, 0, 360, 4).circle(3).extrude(8))
""", False, "Mass distribution mismatch"),
    # held-out 题：用与参考模型不同的建模方式，确认标准答案和题面一致
    ("motor plate via cboreHole", "medium_03_motor_plate", """
r = cq.Workplane("XY").box(100, 70, 10).faces(">Z").workplane().hole(30)
r = r.faces(">Z").workplane(origin=(0, 0)).rect(44, 44, forConstruction=True).vertices().cboreHole(5.5, 10, 5)
for x in (-40, 40):
    slot = cq.Workplane("XY").box(8, 22, 20).translate((x, 0, 0))
    for y in (-11, 11):
        slot = slot.union(cq.Workplane("XY", origin=(x, y, -10)).circle(4).extrude(20))
    r = r.cut(slot)
result = r
""", True, "PASS"),
    ("slot length measured between centers", "medium_03_motor_plate", """
r = cq.Workplane("XY").box(100, 70, 10).faces(">Z").workplane().hole(30)
r = r.faces(">Z").workplane(origin=(0, 0)).rect(44, 44, forConstruction=True).vertices().cboreHole(5.5, 10, 5)
result = r.cut(cq.Workplane("XY", origin=(0, 0, -5)).pushPoints([(-40, 0), (40, 0)]).slot2D(38, 8, 90).extrude(10))
""", False, "Volume mismatch"),
    ("pillow block from boxes and cylinder", "hard_03_pillow_block", """
r = cq.Workplane("XY").box(90, 40, 12, centered=(True, True, False))
r = r.union(cq.Workplane("XY", origin=(0, 0, 12)).box(40, 24, 33, centered=(True, True, False)))
r = r.union(cq.Workplane("XZ", origin=(0, 12, 45)).circle(20).extrude(24))
for s in (-1, 1):
    r = r.union(cq.Workplane("XZ", origin=(0, 3, 0)).polyline([(s * 20, 12), (s * 30, 12), (s * 20, 32)]).close().extrude(6))
    r = r.cut(cq.Workplane("XY", origin=(s * 35, 0, -1)).circle(4.5).extrude(20))
result = r.cut(cq.Workplane("XZ", origin=(0, 50, 45)).circle(11).extrude(100))
""", True, "PASS"),
    # 孔壁被 both=True 断成两个面，几何正确：必须通过
    ("holes cut with both=True", "hard_01_u_clevis", """
r = cq.Workplane("XY").box(50, 30, 10, centered=(True, True, False))
for x in (-21, 21):
    r = r.union(cq.Workplane("XY").box(8, 30, 40, centered=(True, True, False)).translate((x, 0, 0)))
r = r.cut(cq.Workplane("YZ", origin=(21, 0, 28)).circle(5).extrude(60, both=True))
result = r.cut(cq.Workplane("XY", origin=(0, 0, 5)).circle(3).extrude(30, both=True))
""", True, "PASS"),
    ("v-block from box and cutters", "hard_04_v_block", """
r = cq.Workplane("XY").box(80, 50, 40, centered=(True, True, False))
r = r.cut(cq.Workplane("XZ", origin=(0, 40, 0)).polyline([(-18, 40), (18, 40), (0, 22)]).close().extrude(80))
r = r.cut(cq.Workplane("XY", origin=(0, 0, 14)).box(4, 80, 12, centered=(True, True, False)))
for s in (-1, 1):
    r = r.cut(cq.Workplane("XY", origin=(s * 40, 0, 10)).box(12, 80, 8, centered=(True, True, False)))
    r = r.cut(cq.Workplane("XZ", origin=(s * 22, 40, 9)).circle(3.5).extrude(80))
result = r
""", True, "PASS"),
    ("v-block without relief slot", "hard_04_v_block", """
r = cq.Workplane("XY").box(80, 50, 40, centered=(True, True, False))
r = r.cut(cq.Workplane("XZ", origin=(0, 40, 0)).polyline([(-18, 40), (18, 40), (0, 22)]).close().extrude(80))
for s in (-1, 1):
    r = r.cut(cq.Workplane("XY", origin=(s * 40, 0, 10)).box(12, 80, 8, centered=(True, True, False)))
    r = r.cut(cq.Workplane("XZ", origin=(s * 22, 40, 9)).circle(3.5).extrude(80))
result = r
""", False, "Volume mismatch"),
    ("pillow block without ribs", "hard_03_pillow_block", """
r = cq.Workplane("XY").box(90, 40, 12, centered=(True, True, False))
r = r.union(cq.Workplane("XY", origin=(0, 0, 12)).box(40, 24, 33, centered=(True, True, False)))
r = r.union(cq.Workplane("XZ", origin=(0, 12, 45)).circle(20).extrude(24))
for s in (-1, 1):
    r = r.cut(cq.Workplane("XY", origin=(s * 35, 0, -1)).circle(4.5).extrude(20))
result = r.cut(cq.Workplane("XZ", origin=(0, 50, 45)).circle(11).extrude(100))
""", False, "Face count mismatch"),
]


def run_self_tests() -> None:
    with open("tasks.json", "r", encoding="utf-8") as f:
        gts = {t["task_id"]: t["ground_truth"] for t in json.load(f)}

    with ProcessPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(
                evaluate_code,
                f'import cadquery as cq\n{code}\ncq.exporters.export(result, "output.step")\n',
                gts[task_id],
            )
            for _, task_id, code, _, _ in SELF_TESTS
        ]
        results = [f.result() for f in futures]

    failures = []
    for (name, task_id, _, should_pass, text), res in zip(SELF_TESTS, results):
        ok = res["overall_pass"] == should_pass and text in res["feedback"]
        print(f"[{'OK' if ok else 'FAILED'}] {name} ({task_id}): overall_pass={res['overall_pass']}")
        if not ok:
            failures.append(f"{name}: expected pass={should_pass} with {text!r}, got:\n{res['feedback']}")
    assert not failures, "\n\n".join(failures)
    print(f"\nAll {len(SELF_TESTS)} evaluator self-tests passed.")


if __name__ == "__main__":
    run_self_tests()
