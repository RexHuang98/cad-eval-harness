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

8 mechanical & robotics parts across 3 difficulty tiers: 6 development tasks, and 2 held-out tasks added after the skill prompt was finished. Every figure below comes from repeated runs, because first answers differ between runs even at temperature 0.

### Effect of the skill prompt on the development tasks

`skill_prompt.md` was rewritten to target the failures seen with the original version. Pass@1 covers 10 runs per prompt. Pass@3 uses diagnostic feedback and covers 5 runs with the original prompt and 10 with the revised one.

| Task ID | Difficulty | Pass@1, original | Pass@1, revised | Pass@3, original | Pass@3, revised |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `easy_01_hollow_cylinder` | Easy | 9/10 | 8/10 | 5/5 | 9/10 |
| `easy_02_mounting_plate` | Easy | 6/10 | 10/10 | 5/5 | 10/10 |
| `medium_01_l_bracket` | Medium | 0/10 | **9/10** | 0/5 | 9/10 |
| `medium_02_stepped_flange` | Medium | 6/10 | 8/10 | 4/5 | 10/10 |
| `hard_01_u_clevis` | Hard | 1/10 | **9/10** | 3/5 | 10/10 |
| `hard_02_sensor_enclosure` | Hard | 0/10 | 3/10 | 0/5 | 8/10 |
| **All tasks** | | **22/60 (36.7%)** | **47/60 (78.3%)** | **17/30 (56.7%)** | **56/60 (93.3%)** |

What changed in the 60 first attempts:

| | Original | Revised |
| :--- | :---: | :---: |
| Execution errors | 22 | 2 |
| of which invented keyword arguments | 11 | 0 |
| Code that adds unrequested fillets | 29 | 0 |
| Code that uses `faces(...).workplane()` | 45 | 0 |

The new rules were written after studying failures on these same six tasks, so this gain is likely optimistic. The held-out tasks below test that.

### Does the prompt gain generalize?

Two parts with features the development tasks do not have, 5 runs per prompt. The prompt was not changed after seeing them.

| Held-out task | Pass@1, original | Pass@1, revised | Pass@3, original | Pass@3, revised |
| :--- | :---: | :---: | :---: | :---: |
| `medium_03_motor_plate` (counterbores, slots) | 0/5 | **5/5** | 2/5 | 5/5 |
| `hard_03_pillow_block` (arched profile, ribs, cross bore) | 0/5 | 0/5 | 1/5 | 1/5 |
| **Both** | **0/10** | **5/10** | **3/10** | **6/10** |

**Partly.** The gain carries over fully to the plate with holes and slots, which resembles the development tasks, and not at all to the pillow block, which is built from extruded profiles. Two tasks are too few to estimate the average gain on new parts.

### Effect of diagnostic feedback

Measured with the original prompt: 5 runs with diagnostics, and 5 with a control that says only that the script failed, not why.

| | With feedback | No feedback |
| :--- | :---: | :---: |
| Pass@3, mean per run | 3.4/6 (56.7%) | 3.8/6 (63.3%) |
| Failed first attempts recovered | 8/21 (38%) | 6/17 (35%) |

Retrying helps, but this feedback had **no measurable extra benefit** (Fisher's exact test, p = 1.0). The sample is small: the difference in recovery rate is uncertain by about 30 percentage points either way. The control has not been repeated with the revised prompt.

### Data and checks

Raw results are in `results/`: `eval_report_baseline_*` (original prompt), `eval_report_no_feedback_*` (control), `eval_report_skill_v2_*` (revised prompt), and `eval_report_heldout_v1_*` / `eval_report_heldout_v2_*` (held-out tasks, original and revised prompt). The original prompt is kept in `prompts/skill_prompt_v1.md`. All 192 exported parts were also compared with separately written reference solids by volume overlap, and every verdict matched.

This README once reported 3/6 and 5/6 as evidence of a gain from self-repair. Those figures are withdrawn: they came from a single run and a weaker verifier that accepted four wrong parts.

## Observed Engineering Failure Modes

With the original prompt:

1. **API & Selector Hallucination (L1):** The model invented keyword arguments such as `workplane(plane=...)`, `Workplane(centered=...)` and `workplane(centerPoint=...)`, and invalid selector strings.
2. **Workplane Origin Carry-Over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This puts side-wall holes at the wrong height or outside the part.
3. **Local Axis Confusion (L3):** On `medium_01`, `transformed(offset=(0, 0, h))` was used to raise a hole on a side wall, but local Z is the face normal, so the hole moved outward instead of up.
4. **Offset From a Solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass and the holes barely cut the disc.
5. **Misread Face Dimensions (L3):** `hard_02` often got its cable hole on a 70 x 30 mm wall instead of a 50 x 30 mm wall.
6. **Unrequested Decorative Features:** About half of first attempts tried to add fillets nobody asked for.

Still present with the revised prompt:

7. **Cutting Into Air (L3):** 4 of the 7 failed first attempts on `hard_02` started the cable hole at the outer face and extruded away from the part.
8. **Combining Selector Objects With `and` (L1):** On `easy_01`, `selectorA and selectorB` in Python silently keeps only the second selector.
9. **Symmetric Extrusion Length (L3):** On `hard_03`, `extrude(24, both=True)` was used for a 24 mm thick upright, but the length applies to each side, giving 48 mm.
10. **Wrong Bore Direction (L3):** On `hard_03`, a bore specified along Y was cut from the `"YZ"` plane, which runs along X.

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

# Held-out tasks only, with the original prompt
python run_harness.py --repeats 5 --split heldout --prompt-file prompts/skill_prompt_v1.md --tag heldout_v1

# Re-score saved model outputs after a verifier change (no API calls)
python rescore.py
```