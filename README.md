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

9 mechanical & robotics parts across 3 difficulty tiers. Every figure below comes from repeated runs, because first answers differ between runs even at temperature 0.

Three versions of the skill prompt are compared, always with diagnostic feedback for Pass@3:

- **v1:** the original (`prompts/skill_prompt_v1.md`)
- **v2:** rewritten around the failures seen with v1 on the first six tasks (`prompts/skill_prompt_v2.md`)
- **v3:** v2 plus two clarifications, on holes along Y and on `both=True` (current `skill_prompt.md`)

### Effect of the skill prompt on the first six tasks

| Task ID | Difficulty | Pass@1 v1 | Pass@1 v2 | Pass@1 v3 | Pass@3 v1 | Pass@3 v2 | Pass@3 v3 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `easy_01_hollow_cylinder` | Easy | 9/10 | 8/10 | 4/5 | 5/5 | 9/10 | 5/5 |
| `easy_02_mounting_plate` | Easy | 6/10 | 10/10 | 5/5 | 5/5 | 10/10 | 5/5 |
| `medium_01_l_bracket` | Medium | 0/10 | 9/10 | 5/5 | 0/5 | 9/10 | 5/5 |
| `medium_02_stepped_flange` | Medium | 6/10 | 8/10 | 4/5 | 4/5 | 10/10 | 5/5 |
| `hard_01_u_clevis` | Hard | 1/10 | 9/10 | 4/5 | 3/5 | 10/10 | 5/5 |
| `hard_02_sensor_enclosure` | Hard | 0/10 | 3/10 | 1/5 | 0/5 | 8/10 | 3/5 |
| **All six** | | **22/60 (37%)** | **47/60 (78%)** | **23/30 (77%)** | **17/30 (57%)** | **56/60 (93%)** | **28/30 (93%)** |

The v2 rewrite accounts for the whole gain. v3 shows no measurable change on these tasks.

What changed in the 60 first attempts:

| | v1 | v2 |
| :--- | :---: | :---: |
| Execution errors | 22 | 2 |
| of which invented keyword arguments | 11 | 0 |
| Code that adds unrequested fillets | 29 | 0 |
| Code that uses `faces(...).workplane()` | 45 | 0 |

The v2 rules were written after studying failures on these same six tasks, so this gain is likely optimistic. The tasks below were added later to test that.

### Does the prompt gain generalize?

| Added task | Pass@1 v1 | Pass@1 v2 | Pass@1 v3 | Pass@3 v1 | Pass@3 v2 | Pass@3 v3 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `medium_03_motor_plate` (counterbores, slots) | 0/5 | 9/10 | 2/5 | 2/5 | 10/10 | 5/5 |
| `hard_03_pillow_block` (arched profile, ribs) | 0/5 | 0/5 | 3/5* | 1/5 | 1/5 | 3/5* |
| `hard_04_v_block` (profile and holes along Y) | - | 0/5 | 0/5 | - | 1/5 | 0/5 |

\* Not held out for v3: its two clarifications were written from failures on this task.

- **v2 generalizes to plates with holes, not to extruded profiles.** It solves the motor plate, but not the pillow block or the V-block.
- **The v3 clarifications fixed the task they came from, not a new one.** Both errors they target are gone from the pillow block, but on the V-block the holes along Y are still often cut along X.
- **The motor plate dropped from 9/10 to 2/5 on the first attempt with v3** (Fisher's exact test, p = 0.08). The failures are in sketching the slots, which v3 did not change, so this may be chance, but a real side effect cannot be ruled out.

The V-block wording was clarified once. The first version did not say that the relief slot opens into the V-groove, and some answers followed a literal reading. Those runs are excluded here, and both prompts were re-run with the corrected text.

### Effect of diagnostic feedback

Measured with prompt v1 on the first six tasks: 5 runs with diagnostics, and 5 with a control that says only that the script failed, not why.

| | With feedback | No feedback |
| :--- | :---: | :---: |
| Pass@3, mean per run | 3.4/6 (56.7%) | 3.8/6 (63.3%) |
| Failed first attempts recovered | 8/21 (38%) | 6/17 (35%) |

Retrying helps, but this feedback had **no measurable extra benefit** (Fisher's exact test, p = 1.0). The sample is small: the difference in recovery rate is uncertain by about 30 percentage points either way. The control has not been repeated with v2 or v3.

Repair often stalls: with v2 and v3, 26 of 69 retries after a geometry failure returned a part with exactly the same measurements.

### Comparison with DeepSeek

Same tasks and prompt (v3), 5 runs each, thinking at each vendor's lowest level. Each cell is Pass@1 → Pass@3.

| Task ID | `gemini-3.5-flash-lite` (minimal) | `deepseek-flash` (none) |
| :--- | :---: | :---: |
| `easy_01_hollow_cylinder` | 4/5 → 5/5 | 5/5 → 5/5 |
| `easy_02_mounting_plate` | 5/5 → 5/5 | 5/5 → 5/5 |
| `medium_01_l_bracket` | 5/5 → 5/5 | 5/5 → 5/5 |
| `medium_02_stepped_flange` | 4/5 → 5/5 | 5/5 → 5/5 |
| `hard_01_u_clevis` | 4/5 → 5/5 | 5/5 → 5/5 |
| `hard_02_sensor_enclosure` | 1/5 → 3/5 | 1/5 → 1/5 |
| `medium_03_motor_plate` | 2/5 → 5/5 | 0/5 → 5/5 |
| `hard_03_pillow_block` | 3/5 → 3/5 | 5/5 → 5/5 |
| `hard_04_v_block` | 0/5 → 0/5 | 2/5 → 2/5 |
| **All nine** | **28/45 (62%) → 36/45 (80%)** | **33/45 (73%) → 38/45 (84%)** |
| **Average turns** | 1.67 | 1.42 |

- **The overall difference is too small to rank the models.** It could be chance (Fisher's exact test, p = 0.37 for Pass@1), and DeepSeek's runs are close to repeats of each other, so five of them carry less information than five Gemini runs.
- **DeepSeek repaired every execution error and no geometry error.** All 5 retries after a traceback passed. All 14 retries after a geometry failure returned a part with the same measurements.
- **Its failures are consistent.** On the sensor enclosure it drills through both walls instead of one, using the "through the whole part" pattern from the skill prompt. On the V-block it centers the clamp groove cutters on the wrong X position.
- The prompt was tuned on Gemini failures, which may favor Gemini.

### Data and checks

Raw results are in `results/eval_report_<set>_*.json`. The Gemini column above combines `v3_dev`, the motor plate from `v3_heldout`, and `v3_vblock`.

| Set | Prompt | Tasks |
| :--- | :---: | :--- |
| `baseline`, `no_feedback` (control) | v1 | first six |
| `skill_v2` | v2 | first six |
| `heldout_v1`, `heldout_v2` | v1, v2 | motor plate, pillow block |
| `v3_dev` | v3 | first six, pillow block |
| `v3_heldout`, `v2_heldout_b` | v3, v2 | motor plate; V-block with the old wording (excluded above) |
| `v3_vblock`, `v2_vblock` | v3, v2 | V-block |
| `deepseek-flash_none` | v3 | all nine, with DeepSeek |

All 363 exported parts in these sets were also compared with separately written reference solids by volume overlap, and every verdict matched.

This README once reported 3/6 and 5/6 as evidence of a gain from self-repair. Those figures are withdrawn: they came from a single run and a weaker verifier that accepted four wrong parts.

## Observed Engineering Failure Modes

With prompt v1:

1. **API & Selector Hallucination (L1):** The model invented keyword arguments such as `workplane(plane=...)`, `Workplane(centered=...)` and `workplane(centerPoint=...)`, and invalid selector strings.
2. **Workplane Origin Carry-Over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This puts side-wall holes at the wrong height or outside the part.
3. **Local Axis Confusion (L3):** On `medium_01`, `transformed(offset=(0, 0, h))` was used to raise a hole on a side wall, but local Z is the face normal, so the hole moved outward instead of up.
4. **Offset From a Solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass and the holes barely cut the disc.
5. **Misread Face Dimensions (L3):** `hard_02` often got its cable hole on a 70 x 30 mm wall instead of a 50 x 30 mm wall.
6. **Unrequested Decorative Features:** About half of first attempts tried to add fillets nobody asked for.

Still present with v2:

7. **Cutting Into Air (L3):** 4 of the 7 failed first attempts on `hard_02` started the cable hole at the outer face and extruded away from the part.
8. **Combining Selector Objects With `and` (L1):** On `easy_01`, `selectorA and selectorB` in Python silently keeps only the second selector.
9. **Symmetric Extrusion Length (L3):** On `hard_03`, `extrude(24, both=True)` was used for a 24 mm thick upright, but the length applies to each side, giving 48 mm. Not seen again with v3.
10. **Wrong Bore Direction (L3):** On `hard_03`, a bore specified along Y was cut from the `"YZ"` plane, which runs along X. Fixed there by v3, but still common on `hard_04`.

## Quick Start

```bash
conda create -n cad_eval python=3.10 -y
conda activate cad_eval
pip install cadquery google-genai openai python-dotenv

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

# One task only, with an earlier prompt
python run_harness.py --repeats 5 --tasks hard_04_v_block --prompt-file prompts/skill_prompt_v2.md --tag v2_vblock

# Re-score saved model outputs after a verifier change (no API calls)
python rescore.py
```

### Comparing models

Gemini, DeepSeek and Kimi (Moonshot) are supported. Add the keys you need to `.env`:

```bash
GEMINI_API_KEY=...
DEEPSEEK_API_KEY=...
MOONSHOT_API_KEY=...
# Only for keys from the mainland China platform (platform.kimi.com)
MOONSHOT_BASE_URL=https://api.moonshot.cn/v1
```

```bash
python run_harness.py --provider gemini   --thinking minimal --repeats 5
python run_harness.py --provider deepseek --thinking none    --repeats 5
python run_harness.py --provider moonshot --thinking low     --repeats 5 --parallel 2

# Build a Markdown table from the saved summaries (no API calls)
python compare_models.py gemini-3.5-flash-lite_minimal deepseek-flash_none kimi-k3.1-pro_low
```

- The table is refused if the runs used different tasks, prompts, feedback settings or turn limits.
- **Thinking levels are not equivalent across vendors.** Kimi K3 models cannot turn thinking off, so the level is saved with every result and shown in the table.
- Kimi K3 models only run at temperature 1.0. The other models are sent temperature 0, which DeepSeek ignores when thinking is on.
- DeepSeek and Kimi replies are capped at 32,768 output tokens, thinking included. A reply cut off there counts as a failure and is reported separately.
- Other OpenAI-compatible services can be added with one entry in `providers.py`.