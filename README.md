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

6 mechanical & robotics parts across 3 difficulty tiers. The benchmark was run 5 times with diagnostic feedback and 5 times with a control that says only that the script failed, not why. The first attempt is identical in both, so Pass@1 combines all 10 runs.

| Task ID | Difficulty | Pass@1 | Pass@3, with feedback | Pass@3, no feedback | Main failure |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `easy_01_hollow_cylinder` | Easy | 9/10 | 5/5 | 5/5 | Invented selector |
| `easy_02_mounting_plate` | Easy | 6/10 | 5/5 | 5/5 | Unrequested corner fillets |
| `medium_01_l_bracket` | Medium | 0/10 | 0/5 | 0/5 | Holes missing or in the wrong position |
| `medium_02_stepped_flange` | Medium | 6/10 | 4/5 | 5/5 | Invented arguments; missing or blind holes |
| `hard_01_u_clevis` | Hard | 1/10 | 3/5 | 2/5 | Invented arguments and selectors |
| `hard_02_sensor_enclosure` | Hard | 0/10 | 0/5 | 2/5 | Cable hole on the wrong wall or at the wrong height |
| **Mean per run** | **6 Tasks** | **2.2/6 (36.7%)** | **3.4/6 (56.7%)** | **3.8/6 (63.3%)** | |
| **Range across runs** | | 1 to 3 | 3 to 4 | 3 to 5 | |
| **Failed first attempts recovered** | | | **8/21 (38%)** | **6/17 (35%)** | |

**What this shows**

- **Retrying helps; the current feedback has no measurable extra benefit.** Up to two more attempts raised the pass rate with or without diagnostics, and recovery rates were almost the same (Fisher's exact test, p = 1.0).
- **The sample is small.** The difference in recovery rate is uncertain by about 30 percentage points either way, so a moderate benefit or harm from feedback is still possible.
- **Single runs are noisy.** Even at temperature 0, first answers differ between runs and Pass@1 ranged from 1 to 3.

Source: `results/eval_report_baseline_*.json` (with feedback) and `results/eval_report_no_feedback_*.json` (control). All 83 exported parts were also compared with separately written reference solids by volume overlap, and every verdict matched.

This README once reported 3/6 and 5/6 as evidence of a gain from self-repair. Those figures are withdrawn: they came from a single run and a weaker verifier that accepted four wrong parts.

## Observed Engineering Failure Modes

1. **API & Selector Hallucination (L1):** 27 of the 52 failed turns in the five feedback runs were execution errors, and 15 of those were invented keyword arguments such as `workplane(plane=...)`, `Workplane(centered=...)` and `workplane(centerPoint=...)`.
2. **Workplane Origin Carry-Over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This puts side-wall holes at the wrong height or outside the part.
3. **Local Axis Confusion (L3):** On `medium_01`, `transformed(offset=(0, 0, h))` was used to raise a hole on a side wall, but local Z is the face normal, so the hole moved outward instead of up.
4. **Offset From a Solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass and the holes barely cut the disc.
5. **Misread Face Dimensions (L3):** In 4 of the 5 feedback runs, `hard_02` got its cable hole on a 70 x 30 mm wall instead of a 50 x 30 mm wall.
6. **Unrequested Decorative Features:** In the feedback runs, 16 of 30 first attempts added fillets nobody asked for.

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

# Control: retry without telling the model what went wrong
python run_harness.py --repeats 5 --no-feedback

# Re-score saved model outputs after a verifier change (no API calls)
python rescore.py
```