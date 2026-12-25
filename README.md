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
* **L2 (Topological Validity):** Single connected solid (`len(solids) == 1`) and watertight B-Rep validity (`solid.isValid()`).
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

6 mechanical & robotics parts across 3 difficulty tiers:

| Task ID | Difficulty | Pass@1 (Zero-shot + Skill) | Pass@3 (With Harness) | Turns Used | Outcome |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `easy_01_hollow_cylinder` | Easy | PASS | PASS | 1 | Exact match |
| `easy_02_mounting_plate` | Easy | PASS | PASS | 1 | Exact match |
| `medium_01_l_bracket` | Medium | FAIL | FAIL | 3 | Turn 2 wall hole 5 mm too low; turn 3 moved the wall outside the base |
| `medium_02_stepped_flange` | Medium | PASS | PASS | 1 | Exact match |
| `hard_01_u_clevis` | Hard | FAIL | **PASS** | 3 | Repaired after a crash and a misplaced-hole diagnosis |
| `hard_02_sensor_enclosure` | Hard | FAIL | FAIL | 3 | Cable hole on the wrong wall, at the top edge |
| **Overall** | **6 Tasks** | **3/6 (50.0%)** | **4/6 (66.7%)** | — | Self-repair recovered 1 of 3 failures |

Source: `results/eval_report.json`. Hole positions in every exported part were also measured separately and agree with these verdicts.

**Treat these numbers as one sample.** An earlier run with the same model, prompts and temperature 0 scored only 1/6 on Pass@1 under the same verifier (`results/eval_report_run1_rescored.json`), and every first-turn answer differed between the two runs. Six tasks run once cannot separate a real improvement from this variation, so comparing prompts or models needs repeated runs.

This README previously reported 3/6 and 5/6 for that earlier run. Those figures came from a weaker verifier that checked only bounding box and volume at 2% and accepted four wrong parts.

## Observed Engineering Failure Modes

Seen across both runs:

1. **API & Selector Hallucination (L1):** The model invented CadQuery arguments (`workplane(centerPoint=...)`, `workplane(center=...)`) and selector strings (`edges("|Y and Z[3]")`). Returning the traceback produced a script that ran on the next turn, but the geometry was still wrong.
2. **Workplane Origin Carry-Over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This misplaced holes in `medium_01`, `hard_01` and `hard_02`. The successful `hard_01` repair avoided it by cutting from explicit global planes.
3. **Local Axis Confusion (L3):** On `medium_01`, `transformed(offset=(0, 0, h))` was used to raise a hole on a side wall, but local Z is the face normal, so the hole moved outward instead of up.
4. **Offset From a Solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass. The holes began at `Z=15.43` instead of `Z=8` and barely cut the disc.
5. **Misread Face Dimensions (L3):** In both runs, `hard_02` got its cable hole on a 70 x 30 mm wall instead of a 50 x 30 mm wall.
6. **Unrequested Decorative Features:** The model often added fillets nobody asked for: in 4 of 6 first attempts in the first run, and 2 of 6 in the second.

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

# Re-score saved model outputs after a verifier change (no API calls)
python rescore.py
```