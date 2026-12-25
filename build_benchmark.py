"""定义题目和标准参考模型，测量后写入 tasks.json。

每个参考模型的体积都要与手工推导的公式一致，否则断言失败。
用法: python build_benchmark.py [--show]
"""
import json
import sys
from math import pi

import cadquery as cq

from evaluator import measure_solid


def build_tasks():
    """定义机械零件题及其标准参考模型"""
    raw_tasks = [
        # ---------------- EASY ----------------
        {
            "task_id": "easy_01_hollow_cylinder",
            "difficulty": "Easy",
            "prompt": (
                "Create a hollow cylinder (ring) with an outer diameter of 50 mm, "
                "an inner diameter of 30 mm, and a height of 20 mm. "
                "Apply a 2 mm chamfer to both the inner and outer circular edges on the top face."
            ),
            "analytic_volume": pi * (25**2 - 15**2) * 20 - 2 * pi * 2 * ((25 - 2 / 3) + (15 + 2 / 3)),
            "model": (
                cq.Workplane("XY")
                .circle(25)
                .circle(15)
                .extrude(20)
                .faces(">Z")
                .edges()
                .chamfer(2)
            ),
        },
        {
            "task_id": "easy_02_mounting_plate",
            "difficulty": "Easy",
            "prompt": (
                "Create a rectangular mounting plate of size 80 mm x 50 mm x 8 mm. "
                "Add one central through-hole with a diameter of 20 mm, and four corner "
                "through-holes each with a diameter of 6 mm arranged in a 60 mm x 30 mm "
                "centered rectangular pattern."
            ),
            "analytic_volume": 80 * 50 * 8 - pi * 10**2 * 8 - 4 * pi * 3**2 * 8,
            "model": (
                cq.Workplane("XY")
                .box(80, 50, 8)
                .faces(">Z")
                .workplane()
                .hole(20)
                # hole() 之后栈上是整个实体，必须重新选顶面，否则角孔会从板厚中面开始，只打一半深
                .faces(">Z")
                .workplane()
                .rect(60, 30, forConstruction=True)
                .vertices()
                .hole(6)
            ),
        },
        # ---------------- MEDIUM ----------------
        {
            "task_id": "medium_01_l_bracket",
            "difficulty": "Medium",
            "prompt": (
                "Create an L-shaped motor mounting bracket. The horizontal base plate is "
                "60 mm long (X), 40 mm wide (Y), and 6 mm thick (Z). A vertical wall of "
                "thickness 6 mm (X), width 40 mm (Y), and total height 50 mm (Z, measured from the bottom of the base) "
                "is flush with one 40 mm edge of the base. "
                "Add two 5 mm diameter through-holes on the base plate spaced 20 mm apart along Y, "
                "centered at 40 mm from the outer face of the vertical wall. "
                "Add one 16 mm diameter through-hole centered along Y on the vertical wall, "
                "at a height of 30 mm from the bottom of the base."
            ),
            "analytic_volume": 60 * 40 * 6 + 6 * 40 * 44 - 2 * pi * 2.5**2 * 6 - pi * 8**2 * 6,
            "model": (
                cq.Workplane("XY")
                .box(60, 40, 6, centered=(True, True, False))
                .union(
                    cq.Workplane("XY")
                    .center(-27, 0)
                    .box(6, 40, 50, centered=(True, True, False))
                )
                .cut(
                    cq.Workplane("XY")
                    .pushPoints([(10, 10), (10, -10)])
                    .circle(2.5)
                    .extrude(10)
                )
                .cut(
                    cq.Workplane("YZ")
                    .center(0, 30)
                    .circle(8)
                    .extrude(-40)
                )
            ),
        },
        {
            "task_id": "medium_02_stepped_flange",
            "difficulty": "Medium",
            "prompt": (
                "Create a stepped circular shaft flange. The base disc has an outer diameter of 80 mm "
                "and a thickness of 8 mm. On top of the base disc, add a concentric cylindrical boss "
                "with a diameter of 40 mm and an additional height of 16 mm (total part height 24 mm). "
                "Add a central through-bore of diameter 20 mm passing through the entire part. "
                "Add 4 equally spaced through-holes of diameter 6 mm on the base disc at a pitch circle diameter (PCD) of 60 mm."
            ),
            "analytic_volume": pi * 40**2 * 8 + pi * 20**2 * 16 - pi * 10**2 * 24 - 4 * pi * 3**2 * 8,
            "model": (
                cq.Workplane("XY")
                .circle(40)
                .extrude(8)
                .faces(">Z")
                .workplane()
                .circle(20)
                .extrude(16)
                .faces(">Z")
                .workplane()
                .hole(20)
                .faces("<Z")
                .workplane()
                .polarArray(30, 0, 360, 4)
                .hole(6, 8)
            ),
        },
        # ---------------- HARD ----------------
        {
            "task_id": "hard_01_u_clevis",
            "difficulty": "Hard",
            "prompt": (
                "Create a U-shaped clevis mount. The horizontal base is 50 mm (X) x 30 mm (Y) x 10 mm (Z). "
                "Two parallel vertical side walls rise from the two opposite 30 mm edges of the base; "
                "each wall is 8 mm thick (X), 30 mm wide (Y), and reaches a total height of 40 mm (Z) from the bottom. "
                "Add a 10 mm diameter horizontal pin hole passing through both vertical walls along the X axis, "
                "centered along Y and at a height of 28 mm from the bottom. "
                "Add a central 6 mm diameter vertical through-hole in the base."
            ),
            "analytic_volume": 50 * 30 * 10 + 2 * 8 * 30 * 30 - 2 * pi * 5**2 * 8 - pi * 3**2 * 10,
            "model": (
                cq.Workplane("XY")
                .box(50, 30, 10, centered=(True, True, False))
                .union(
                    cq.Workplane("XY")
                    .center(-21, 0)
                    .box(8, 30, 40, centered=(True, True, False))
                )
                .union(
                    cq.Workplane("XY")
                    .center(21, 0)
                    .box(8, 30, 40, centered=(True, True, False))
                )
                .cut(
                    cq.Workplane("YZ")
                    .workplane(offset=-30)
                    .center(0, 28)
                    .circle(5)
                    .extrude(60)
                )
                .cut(cq.Workplane("XY").circle(3).extrude(15))
            ),
        },
        {
            "task_id": "hard_02_sensor_enclosure",
            "difficulty": "Hard",
            "prompt": (
                "Create an open-top rectangular sensor housing with outer dimensions "
                "70 mm (X) x 50 mm (Y) x 30 mm (Z). Hollow out the interior from the top face "
                "leaving a uniform wall thickness and bottom floor thickness of 4 mm "
                "(so the inner cavity is 62 mm x 42 mm x 26 mm deep). "
                "Add one 12 mm diameter circular cable pass-through hole centered on one of the "
                "50 mm x 30 mm side walls (at 15 mm height from the bottom)."
            ),
            "analytic_volume": 70 * 50 * 30 - 62 * 42 * 26 - pi * 6**2 * 4,
            "model": (
                cq.Workplane("XY")
                .box(70, 50, 30, centered=(True, True, False))
                .cut(
                    cq.Workplane("XY")
                    .workplane(offset=4)
                    .box(62, 42, 30, centered=(True, True, False))
                )
                .cut(
                    cq.Workplane("YZ")
                    .workplane(offset=20)
                    .center(0, 15)
                    .circle(6)
                    .extrude(30)
                )
            ),
        },
        # ---------------- HELD-OUT：编写 skill_prompt.md 时没有参考过的题，不要据此调 prompt ----------------
        {
            "task_id": "medium_03_motor_plate",
            "difficulty": "Medium",
            "split": "heldout",
            "prompt": (
                "Create a motor mounting plate of size 100 mm (X) x 70 mm (Y) x 10 mm (Z). "
                "Add a central pilot through-bore with a diameter of 30 mm. "
                "Add four counterbored screw holes in a centered 44 mm x 44 mm square pattern: each has a "
                "5.5 mm diameter through-hole and a 10 mm diameter counterbore that is 5 mm deep from the top face. "
                "Add two through-slots with semicircular ends, centered 40 mm to either side of the plate center along X "
                "and centered along Y. Each slot runs along Y, with an overall length of 30 mm "
                "(including the rounded ends) and a width of 8 mm."
            ),
            "analytic_volume": (
                100 * 70 * 10 - pi * 15**2 * 10
                - 4 * (pi * 2.75**2 * 5 + pi * 5**2 * 5)
                - 2 * (22 * 8 + pi * 4**2) * 10
            ),
            "model": (
                cq.Workplane("XY")
                .box(100, 70, 10, centered=(True, True, False))
                .cut(cq.Workplane("XY").circle(15).extrude(10))
                .cut(cq.Workplane("XY").rect(44, 44, forConstruction=True).vertices().circle(2.75).extrude(10))
                .cut(
                    cq.Workplane("XY", origin=(0, 0, 5))
                    .rect(44, 44, forConstruction=True)
                    .vertices()
                    .circle(5)
                    .extrude(5)
                )
                .cut(cq.Workplane("XY").pushPoints([(-40, 0), (40, 0)]).slot2D(30, 8, 90).extrude(10))
            ),
        },
        {
            # 原为 held-out；prompt v3 参考了它的失败案例，因此转为 dev
            "task_id": "hard_03_pillow_block",
            "difficulty": "Hard",
            "prompt": (
                "Create a pillow block bearing support. The base is 90 mm (X) x 40 mm (Y) x 12 mm (Z). "
                "Centered on top of the base is an upright that is 40 mm wide (X) and 24 mm thick (Y). "
                "Its two sides rise vertically to the bore axis, which is 45 mm above the bottom of the base, and its top "
                "is a semicircle of radius 20 mm centered on the bore axis (total part height 65 mm). "
                "Add a 22 mm diameter through-bore running along Y on the bore axis, centered along X. "
                "Add two 9 mm diameter vertical through-holes in the base, 35 mm to either side of the center along X "
                "and centered along Y. "
                "Add two triangular ribs, one on each side of the upright, each 6 mm thick (Y) and centered along Y. "
                "Each rib is a right triangle that extends 10 mm outward (X) along the top of the base and "
                "20 mm up (Z) the side of the upright."
            ),
            "analytic_volume": (
                90 * 40 * 12 + 40 * 33 * 24 + pi * 20**2 / 2 * 24 - pi * 11**2 * 24
                - 2 * pi * 4.5**2 * 12 + 2 * (10 * 20 / 2) * 6
            ),
            "model": (
                cq.Workplane("XY")
                .box(90, 40, 12, centered=(True, True, False))
                .union(
                    # 立柱与两侧筋板画在 XZ 平面，沿 Y 对称拉伸
                    cq.Workplane("XZ")
                    .moveTo(-20, 12)
                    .lineTo(20, 12)
                    .lineTo(20, 45)
                    .threePointArc((0, 65), (-20, 45))
                    .close()
                    .extrude(12, both=True)
                )
                .union(cq.Workplane("XZ").polyline([(20, 12), (30, 12), (20, 32)]).close().extrude(3, both=True))
                .union(cq.Workplane("XZ").polyline([(-20, 12), (-30, 12), (-20, 32)]).close().extrude(3, both=True))
                .cut(cq.Workplane("XZ", origin=(0, 0, 45)).circle(11).extrude(30, both=True))
                .cut(cq.Workplane("XY").pushPoints([(-35, 0), (35, 0)]).circle(4.5).extrude(12))
            ),
        },
        {
            "task_id": "hard_04_v_block",
            "difficulty": "Hard",
            "split": "heldout",
            "prompt": (
                "Create a V-block. The block is 80 mm (X) x 50 mm (Y) x 40 mm (Z). "
                "Cut a symmetric V-groove into the top face, centered along X and running along Y through the full length "
                "of the block. The V-groove is 36 mm wide at the top face and 18 mm deep, and its two walls meet at a sharp line. "
                "At the bottom of the V, cut a rectangular relief slot that is 4 mm wide (X), centered along X, and runs along Y "
                "through the full length; the floor of the relief slot is 14 mm above the bottom of the block. "
                "The relief slot opens into the V-groove over its full 4 mm width, with no material left between them. "
                "Cut one rectangular clamp groove into each of the two side faces (-X and +X). Each clamp groove is 6 mm deep (X) "
                "and 8 mm high (Z), runs along Y through the full length, and its lower edge is 10 mm above the bottom of the block. "
                "Add two 7 mm diameter through-holes running along Y, 22 mm to either side of the center along X and "
                "9 mm above the bottom of the block."
            ),
            # 截面积：外框 - V 槽 - 退刀槽（V 底以下 4x8，加上 V 壁与槽之间的 4）- 两条夹持槽
            "analytic_volume": (80 * 40 - 36 * 18 / 2 - (4 * 8 + 4) - 2 * 6 * 8) * 50 - 2 * pi * 3.5**2 * 50,
            "model": (
                cq.Workplane("XZ")
                .polyline([
                    (-40, 0), (40, 0), (40, 10), (34, 10), (34, 18), (40, 18), (40, 40), (18, 40), (2, 24), (2, 14),
                    (-2, 14), (-2, 24), (-18, 40), (-40, 40), (-40, 18), (-34, 18), (-34, 10), (-40, 10),
                ])
                .close()
                .extrude(25, both=True)
                .cut(cq.Workplane("XZ").pushPoints([(-22, 9), (22, 9)]).circle(3.5).extrude(25, both=True))
            ),
        },
    ]

    output_tasks = []
    for item in raw_tasks:
        solids = item["model"].solids().vals()
        assert len(solids) == 1, f"{item['task_id']} is not a single solid!"
        assert solids[0].isValid(), f"{item['task_id']} is not a valid solid!"

        m = measure_solid(solids[0])
        # 参考模型本身也可能写错，所以用手算体积独立核对
        assert abs(m["volume_mm3"] - item["analytic_volume"]) < 0.01, (
            f"{item['task_id']}: reference volume {m['volume_mm3']} != analytic {item['analytic_volume']:.3f}"
        )

        output_tasks.append({
            "task_id": item["task_id"],
            "difficulty": item["difficulty"],
            "split": item.get("split", "dev"),
            "prompt": item["prompt"],
            "ground_truth": {
                **m,
                "bbox_tol_pct": 0.01,
                "volume_tol_pct": 0.005,
                "com_tol_mm": 0.01,
                "gyration_tol_mm": 0.01,
                "must_be_single_solid": True,
            },
        })
        print(f"[OK] {item['task_id']:26s} | BBox: {m['bbox_sorted_mm']} | Vol: {m['volume_mm3']:.1f} mm^3 "
              f"| Faces: {m['num_faces']} | CoM offset: {m['com_offset_mm']}")

    with open("tasks.json", "w", encoding="utf-8") as f:
        json.dump(output_tasks, f, indent=2, ensure_ascii=False)
    print(f"\nSaved {len(output_tasks)} benchmark tasks to tasks.json!")

    # 可选：python build_benchmark.py --show，需要已打开 OCP CAD Viewer
    if "--show" in sys.argv:
        from ocp_vscode import show
        show(raw_tasks[3]["model"])


if __name__ == "__main__":
    build_tasks()
