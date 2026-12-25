# CAD-Eval-Harness: Deterministic Verification & Self-Repair Loop for Text-to-CAD

A lightweight **AI-for-Engineering benchmark and agentic evaluation harness** that evaluates LLMs on parametric 3D CAD generation using **CadQuery (OpenCASCADE B-Rep kernel)**, providing deterministic geometric verification (L1–L3) and closed-loop self-repair.

## Architecture

```mermaid
flowchart LR
    A[Engineering Task Prompt] --> B[CAD Skill Prompt]
    B --> C[LLM Code Generator]
    C --> D[Isolated Subprocess Execution]
    D --> E{Deterministic OCCT Verifier}
    E -->|L1: Exec / L2: Topology / L3: Geometry| F[PASS: Export .step]
    E -->|FAIL: Traceback or Dim Diagnostics| G[Structured Feedback]
    G -->|Max 3 Turns| C
```

## Deterministic Evaluation Hierarchy (L1–L3)

Instead of subjective LLM-as-a-judge scoring, every generated CAD script is executed in an isolated sandbox and verified deterministically via OpenCASCADE:

* **L1 (Execution Pass):** Subprocess execution with timeout, zero runtime errors, and valid `.step` export.
* **L2 (Topological Validity):** Single connected solid (`len(solids) == 1`) and watertight B-Rep validity (`solid.isValid()`) with non-zero volume.
* **L3 (Geometric Accuracy):** All five checks must match the CAD ground truth. None depends on where the part sits, and 90° rotations and mirrored parts are accepted.

| L3 check | Tolerance | What it catches |
| :--- | :---: | :--- |
| Sorted bounding box | 1% | Wrong overall dimensions |
| Volume | 0.5% | Missing or wrongly sized features |
| Face count | exact | Unrequested fillets, blind holes that should be through, stray cuts |
| Center of mass (offset from bounding box center) | 0.01 mm | Features on the wrong face or at the wrong height |
| Radii of gyration | 0.01 mm | Symmetric position errors, such as a wrong bolt circle diameter |

Each reference model's volume is also checked against a hand-derived formula when `tasks.json` is built.

## Quantitative Results (`gemini-3.5-flash-lite`)

6 mechanical & robotics parts across 3 difficulty tiers, with the whole benchmark run 5 times:

| Task ID | Difficulty | Pass@1 (Zero-shot + Skill) | Pass@3 (With Harness) | Main failure |
| :--- | :--- | :---: | :---: | :--- |
| `easy_01_hollow_cylinder` | Easy | 4/5 | 5/5 | Invented selector |
| `easy_02_mounting_plate` | Easy | 3/5 | 5/5 | Unrequested corner fillets |
| `medium_01_l_bracket` | Medium | 0/5 | 0/5 | Wall hole missing or at the wrong height |
| `medium_02_stepped_flange` | Medium | 2/5 | 4/5 | Invented arguments; missing or blind holes |
| `hard_01_u_clevis` | Hard | 0/5 | **3/5** | Invented arguments and selectors |
| `hard_02_sensor_enclosure` | Hard | 0/5 | 0/5 | Cable hole on the wrong wall or at the wrong height |
| **Mean per run** | **6 Tasks** | **1.8/6 (30.0%)** | **3.4/6 (56.7%)** | Self-repair recovered 8 of 21 failed first attempts |
| **Range across runs** | | 1 to 3 | 3 to 4 | |

Source: `results/eval_report_baseline_summary.json` and the five `eval_report_baseline_run*.json` files. All 42 exported parts were also compared with separately written reference solids by volume overlap, and every verdict matched.

**How to read these numbers**

- **Single runs are noisy.** Even at temperature 0, all five first answers differed on every task, and Pass@1 ranged from 1 to 3. Compare prompts or models only over repeated runs.
- **The gain may not all come from feedback.** Extra attempts alone can also raise Pass@3, and there is no control yet that retries without feedback. The clearest sign that feedback helps is `hard_01`, which never passed on the first attempt but was repaired in 3 of 5 runs.
- **Earlier figures are withdrawn.** This README once reported 3/6 and 5/6. Those came from a weaker verifier that checked only bounding box and volume at 2% and accepted four wrong parts.

## Observed Engineering Failure Modes

1. **API & Selector Hallucination (L1):** 27 of the 52 failed turns in the five runs were execution errors, and 15 of those were invented keyword arguments such as `workplane(plane=...)`, `Workplane(centered=...)` and `workplane(centerPoint=...)`.
2. **Workplane Origin Carry-Over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This puts side-wall holes at the wrong height or outside the part.
3. **Local Axis Confusion (L3):** On `medium_01`, `transformed(offset=(0, 0, h))` was used to raise a hole on a side wall, but local Z is the face normal, so the hole moved outward instead of up.
4. **Offset From a Solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass and the holes barely cut the disc.
5. **Misread Face Dimensions (L3):** In 4 of 5 runs, `hard_02` got its cable hole on a 70 x 30 mm wall instead of a 50 x 30 mm wall.
6. **Unrequested Decorative Features:** 16 of 30 first attempts added fillets nobody asked for.

## Quick Start

```bash
conda create -n cad_eval python=3.10 -y
conda activate cad_eval
pip install cadquery google-genai python-dotenv

# 1. Generate deterministic ground truth
python build_benchmark.py

# 2. Check the verifier against known good and bad parts
python evaluator.py

# 3. Run the self-repair evaluation harness (needs GEMINI_API_KEY in .env)
python run_harness.py

# Repeat the benchmark and report mean and range (runs in parallel)
python run_harness.py --repeats 5 --tag baseline

# Re-score saved model outputs after a verifier change (no API calls)
python rescore.py
```