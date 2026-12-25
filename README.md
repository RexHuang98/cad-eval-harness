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

| Task ID | Difficulty | Pass@1 (Zero-shot + Skill) | Pass@3 (With Harness) | Turns Run | Outcome |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `easy_01_hollow_cylinder` | Easy | PASS | PASS | 1 | Exact match |
| `easy_02_mounting_plate` | Easy | FAIL | unknown | 1 | Holes correct, but added unrequested 1 mm corner fillets |
| `medium_01_l_bracket` | Medium | FAIL | FAIL | 3 | Turn 2 wall hole missed the part; turn 3 had a syntax error |
| `medium_02_stepped_flange` | Medium | FAIL | unknown | 1 | Bolt holes only 0.57 mm deep instead of through |
| `hard_01_u_clevis` | Hard | FAIL | unknown | 2 | Base hole cut into the edge of the left wall |
| `hard_02_sensor_enclosure` | Hard | FAIL | FAIL | 3 | Cable hole on the wrong wall, at the bottom edge |
| **Overall** | **6 Tasks** | **1/6 (16.7%)** | **at least 1/6** | — | Gain from self-repair not yet measured |

**These numbers replace an earlier result of 3/6 Pass@1 and 5/6 Pass@3.** The first verifier checked only bounding box and volume at 2%, and accepted four wrong parts. The table re-scores the same saved model outputs with the current verifier (`results/eval_report_rescored.json`). Pass@3 is unknown for three tasks because the original run stopped as soon as the old verifier reported a pass, so the remaining repair turns never ran. Measuring the gain from self-repair needs a fresh run.

## Observed Engineering Failure Modes

1. **API & Selector Hallucination (L1):** The model invented CadQuery arguments (`workplane(centerPoint=...)`) and selector strings (`edges("|Y and Z[3]")`). In all three cases, returning the traceback produced a script that ran on the next turn, although the geometry was still wrong.
2. **Workplane Origin Carry-Over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This misplaced holes in `medium_01`, `hard_01` and `hard_02`.
3. **Offset From a Solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass. The holes began at `Z=15.43` instead of `Z=8` and barely cut the disc.
4. **Inverted Boolean Cut Direction (L3):** On `hard_02`, turn 2 extruded the cavity cut in `+Z` into empty air (184.85% volume error). Volume feedback led the model to fix the cavity on turn 3, but the misplaced cable hole remained.
5. **Unrequested Decorative Features:** The model added fillets nobody asked for in 4 of 6 first attempts.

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