# CAD-Eval-Harness: Deterministic Verification & Self-Repair Loop for Text-to-CAD

A lightweight benchmark that asks LLMs to write **CadQuery** scripts for mechanical parts, checks the resulting solids with the **OpenCASCADE** kernel instead of an LLM judge, and lets the model retry with diagnostics.

## Key Findings

- **Strict verification matters.** An early verifier that checked only size and volume, at 2% tolerance, accepted four wrong parts. Checking face count, center of mass and radii of gyration as well catches them.
- **Rewriting the skill prompt around observed failures doubled first-attempt success**, from 37% to 78% on the six tasks it was written for. The gain carried over to a new plate with holes, but not to new extruded profiles.
- **Diagnostic feedback did not measurably beat a plain retry.** Failed attempts recovered in 8 of 21 cases with diagnostics and 6 of 17 without.
- **Models rarely act on geometric feedback.** `deepseek-flash` returned an unchanged part in all 14 retries after a geometry failure.
- **`deepseek-flash` and `gemini-3.5-flash-lite` are too close to rank:** 73% and 62% on the first attempt, 84% and 80% within three turns.

All of this rests on small samples. See [Limitations](#limitations).

## How It Works

```mermaid
flowchart LR
    A[Engineering Task Prompt] --> B[CAD Skill Prompt]
    B --> C[LLM Code Generator]
    C --> D[Subprocess Execution]
    D --> E{Deterministic OCCT Verifier}
    E -->|L1: Exec / L2: Topology / L3: Geometry| F[PASS: Export .step]
    E -->|FAIL: Traceback or Dim Diagnostics| G[Structured Feedback]
    G -->|Max 3 Turns| C
```

The same workflow in more detail, in Chinese:

![CAD-Eval-Harness 中文工作流程图](docs/workflow.png)

Each script runs in a separate process with a timeout and must pass three levels:

* **L1 (Execution):** The script finishes without errors and exports a `.step` file.
* **L2 (Topology):** The result is a single, valid, watertight solid (`solid.isValid()`) with non-zero volume.
* **L3 (Geometry):** All five checks below match the reference model. None depends on where the part sits, and 90° rotations and mirrored parts are accepted.

| L3 check | Tolerance | What it catches |
| :--- | :---: | :--- |
| Sorted bounding box | 1% | Wrong overall dimensions |
| Volume | 0.5% | Missing or wrongly sized features |
| Face count | exact | Unrequested fillets, blind holes that should be through, stray cuts |
| Center of mass (offset from bounding box center) | 0.01 mm | Features on the wrong face or at the wrong height |
| Radii of gyration | 0.01 mm | Symmetric position errors, such as a wrong bolt circle diameter |

Each reference model's volume is also checked against a hand-derived formula when `tasks.json` is built.

**Pass@1** counts tasks solved on the first attempt, **Pass@3** those solved within three turns.

## Results

The benchmark has 9 mechanical and robotics parts in 3 difficulty tiers. Every figure comes from repeated runs, because first answers differ between runs even at temperature 0.

Three versions of the skill prompt were tested. Unless stated otherwise, the model is `gemini-3.5-flash-lite` and retries include diagnostics.

- **v1:** the original (`prompts/skill_prompt_v1.md`)
- **v2:** rewritten around the failures seen with v1 on the first six tasks (`prompts/skill_prompt_v2.md`)
- **v3:** v2 plus two clarifications, on holes along Y and on `both=True` (current `skill_prompt.md`)

### Model comparison

Prompt v3, 5 runs per model, thinking at each vendor's lowest level. Each cell is Pass@1 → Pass@3.

| Task ID | `gemini-3.5-flash-lite` (minimal) | `deepseek-flash` (none) |
| :--- | :---: | :---: |
| `easy_01_hollow_cylinder` | 4/5 → 5/5 | 5/5 → 5/5 |
| `easy_02_mounting_plate` | 5/5 → 5/5 | 5/5 → 5/5 |
| `medium_01_l_bracket` | 5/5 → 5/5 | 5/5 → 5/5 |
| `medium_02_stepped_flange` | 4/5 → 5/5 | 5/5 → 5/5 |
| `medium_03_motor_plate` | 2/5 → 5/5 | 0/5 → 5/5 |
| `hard_01_u_clevis` | 4/5 → 5/5 | 5/5 → 5/5 |
| `hard_02_sensor_enclosure` | 1/5 → 3/5 | 1/5 → 1/5 |
| `hard_03_pillow_block` | 3/5 → 3/5 | 5/5 → 5/5 |
| `hard_04_v_block` | 0/5 → 0/5 | 2/5 → 2/5 |
| **All nine** | **28/45 (62%) → 36/45 (80%)** | **33/45 (73%) → 38/45 (84%)** |
| **Average turns** | 1.67 | 1.42 |

- **The overall difference could be chance** (Fisher's exact test, p = 0.37 for Pass@1). DeepSeek's runs are also close to repeats of each other, so five of them carry less information than five Gemini runs.
- **DeepSeek repaired every execution error and no geometry error.** All 5 retries after a traceback passed. All 14 retries after a geometry failure returned a part with the same measurements.
- **DeepSeek's failures are consistent.** On the sensor enclosure it drills through both walls instead of one, as in the prompt's "through the whole part" example. On the V-block it puts the clamp groove cutters at the wrong X position.

Kimi (Moonshot) is supported but has not been run yet.

### Effect of the skill prompt on the first six tasks

| Task ID | Pass@1 v1 | Pass@1 v2 | Pass@1 v3 | Pass@3 v1 | Pass@3 v2 | Pass@3 v3 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `easy_01_hollow_cylinder` | 9/10 | 8/10 | 4/5 | 5/5 | 9/10 | 5/5 |
| `easy_02_mounting_plate` | 6/10 | 10/10 | 5/5 | 5/5 | 10/10 | 5/5 |
| `medium_01_l_bracket` | 0/10 | 9/10 | 5/5 | 0/5 | 9/10 | 5/5 |
| `medium_02_stepped_flange` | 6/10 | 8/10 | 4/5 | 4/5 | 10/10 | 5/5 |
| `hard_01_u_clevis` | 1/10 | 9/10 | 4/5 | 3/5 | 10/10 | 5/5 |
| `hard_02_sensor_enclosure` | 0/10 | 3/10 | 1/5 | 0/5 | 8/10 | 3/5 |
| **All six** | **22/60 (37%)** | **47/60 (78%)** | **23/30 (77%)** | **17/30 (57%)** | **56/60 (93%)** | **28/30 (93%)** |

The v2 rewrite accounts for the whole gain. v3 shows no measurable change on these tasks.

What changed in the 60 first attempts:

| | v1 | v2 |
| :--- | :---: | :---: |
| Execution errors | 22 | 2 |
| of which invented keyword arguments | 11 | 0 |
| Code that adds unrequested fillets | 29 | 0 |
| Code that uses `faces(...).workplane()` | 45 | 0 |

The v2 rules were written after studying failures on these same six tasks, so this gain is likely optimistic. Three tasks were added later to test that.

### Does the prompt gain generalize?

| Added task | Pass@1 v1 | Pass@1 v2 | Pass@1 v3 | Pass@3 v1 | Pass@3 v2 | Pass@3 v3 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `medium_03_motor_plate` (counterbores, slots) | 0/5 | 9/10 | 2/5 | 2/5 | 10/10 | 5/5 |
| `hard_03_pillow_block` (arched profile, ribs) | 0/5 | 0/5 | 3/5* | 1/5 | 1/5 | 3/5* |
| `hard_04_v_block` (profile and holes along Y) | - | 0/5 | 0/5 | - | 1/5 | 0/5 |

\* Not held out for v3: its two clarifications were written from failures on this task.

- **v2 generalizes to plates with holes, not to extruded profiles.** It solves the motor plate, but not the pillow block or the V-block.
- **The v3 clarifications fixed the task they came from, not a new one.** Both errors they target are gone from the pillow block, but on the V-block Gemini still often cuts the holes along X instead of Y.
- **The motor plate dropped from 9/10 to 2/5 on the first attempt with v3** (p = 0.08). The failures are in sketching the slots, which v3 did not change, so this may be chance, but a real side effect cannot be ruled out.

### Effect of diagnostic feedback

Measured with prompt v1 on the first six tasks: 5 runs with diagnostics, and 5 with a control that says only that the script failed, not why.

| | With feedback | No feedback |
| :--- | :---: | :---: |
| Pass@3 | 17/30 (57%) | 19/30 (63%) |
| Failed first attempts recovered | 8/21 (38%) | 6/17 (35%) |

Retrying helps, but this feedback had **no measurable extra benefit** (p = 1.0). The sample is small: the difference in recovery rate is uncertain by about 30 percentage points either way. The control has not been repeated with v2 or v3.

Repair often stalls. With v2 and v3, 26 of Gemini's 72 retries after a geometry failure returned a part with exactly the same measurements. The feedback says how far the whole part is off, but not which feature is wrong.

## Observed Failure Modes

Gemini with prompt v1:

1. **API and selector hallucination (L1):** Invented keyword arguments such as `workplane(plane=...)`, `Workplane(centered=...)` and `workplane(centerPoint=...)`, and invalid selector strings.
2. **Workplane origin carry-over (L3):** By default, `faces(...).workplane()` projects the *previous* workplane's origin onto the new face; it does not use the face center or the global origin. This puts side-wall holes at the wrong height or outside the part.
3. **Local axis confusion (L3):** On `medium_01`, `transformed(offset=(0, 0, h))` was used to raise a hole on a side wall, but local Z is the face normal, so the hole moved outward instead of up.
4. **Offset from a solid (L3):** On `medium_02`, `workplane(offset=8)` was called on the whole solid, so the offset started at its center of mass and the holes barely cut the disc.
5. **Misread face dimensions (L3):** `hard_02` often got its cable hole on a 70 x 30 mm wall instead of a 50 x 30 mm wall.
6. **Unrequested decorative features:** About half of first attempts tried to add fillets nobody asked for.

Gemini with prompt v2:

7. **Cutting into air (L3):** 4 of the 7 failed first attempts on `hard_02` started the cable hole at the outer face and extruded away from the part.
8. **Combining selector objects with `and` (L1):** On `easy_01`, `selectorA and selectorB` in Python silently keeps only the second selector.
9. **Symmetric extrusion length (L3):** On `hard_03`, `extrude(24, both=True)` was used for a 24 mm thick upright, but the length applies to each side, giving 48 mm. Not seen again with v3.
10. **Wrong bore direction (L3):** On `hard_03`, a bore specified along Y was cut from the `"YZ"` plane, which runs along X. Fixed there by v3, but still common on `hard_04`.

DeepSeek with prompt v3:

11. **Cutting both walls (L3):** On `hard_02`, the cable hole starts far outside the part and runs all the way through it, although the task and the prompt both limit it to one wall.
12. **Centered rectangle at an edge (L3):** On `hard_04`, `rect(6, ...)` was placed at the block's face or at the groove floor. `rect` is centered, so one groove is only half as deep and the other is shifted 3 mm inward.
13. **Broken sketch left in the script (L1):** On `medium_03`, every first attempt contained a slot outline with a zero-length line, followed by a correct version of the same slot. The script crashed before reaching it.

## Limitations

- **Small samples:** 9 tasks and 5 to 10 runs per setting. Only large differences are detectable.
- **The prompt was tuned on Gemini failures**, which may favor Gemini in the comparison.
- **Thinking levels are not equivalent across vendors**, so the comparison is between settings, not between models at their best.
- **The feedback reveals reference measurements**, such as the expected volume and center of mass. A real user would not have these.
- **Generated code is not fully sandboxed.** It runs in a temporary directory with a timeout and without API keys in its environment, but it can still access files and the network.

## Quick Start

```bash
conda create -n cad_eval python=3.10 -y
conda activate cad_eval
pip install -r requirements.txt

# 1. Generate deterministic ground truth
python build_benchmark.py

# 2. Check the verifier against known good and bad parts
python evaluator.py

# 3. Run the benchmark once (needs GEMINI_API_KEY in .env)
python run_harness.py

# Repeat it and report mean and range (runs in parallel)
python run_harness.py --repeats 5 --tag my_run

# Control: retry without telling the model what went wrong
python run_harness.py --repeats 5 --no-feedback --tag my_control

# One task only, with an earlier prompt
python run_harness.py --repeats 5 --tasks hard_04_v_block --prompt-file prompts/skill_prompt_v2.md --tag my_vblock

# Re-score saved model outputs after a verifier change (no API calls)
python rescore.py
```

Runs with the same tag overwrite each other's results.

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
- Kimi K3 models cannot turn thinking off and only run at temperature 1.0. The other models are sent temperature 0, which DeepSeek ignores when thinking is on.
- DeepSeek and Kimi replies are capped at 32,768 output tokens, thinking included. A reply cut off there counts as a failure and is reported separately.
- Other OpenAI-compatible services can be added with one entry in `providers.py`.

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `build_benchmark.py` | Reference models; writes `tasks.json` |
| `tasks.json` | Task prompts, ground truth, and the `dev` / `heldout` split |
| `skill_prompt.md`, `prompts/` | Current and earlier skill prompts |
| `evaluator.py` | L1–L3 verifier and its self-tests |
| `run_harness.py` | Self-repair loop, repeated runs and summaries |
| `providers.py` | Model APIs, retries and thinking levels |
| `compare_models.py` | Markdown comparison table from saved summaries |
| `rescore.py` | Re-grades saved outputs |
| `results/` | Raw model outputs, verdicts and summaries |
| `docs/` | Workflow diagram used in this README |

## Data and Checks

Raw results are in `results/eval_report_<set>_*.json`:

| Set | Prompt | Tasks |
| :--- | :---: | :--- |
| `baseline`, `no_feedback` (control) | v1 | first six |
| `skill_v2` | v2 | first six |
| `heldout_v1`, `heldout_v2` | v1, v2 | motor plate, pillow block |
| `v3_dev` | v3 | first six, pillow block |
| `v3_heldout`, `v2_heldout_b` | v3, v2 | motor plate; V-block with the old wording (excluded) |
| `v3_vblock`, `v2_vblock` | v3, v2 | V-block |
| `deepseek-flash_none` | v3 | all nine, with DeepSeek |

- **Gemini column of the model comparison:** `v3_dev`, the motor plate from `v3_heldout`, and `v3_vblock`.
- **Excluded V-block runs:** the first task text did not say that the relief slot opens into the V-groove, and some answers followed a literal reading. The text was clarified and both prompts were re-run.
- **Independent check:** all 363 exported parts in these sets were also compared with separately written reference solids by volume overlap, and every verdict matched.
- **Withdrawn figures:** this README once reported 3/6 and 5/6 as evidence of a gain from self-repair. They came from a single run (`eval_report.json`) and the early verifier.

## Next Steps

1. Feedback that names the wrong feature, compared with the current feedback and with none.
2. A Kimi run with the same tasks and prompt.
3. More held-out tasks, especially extruded profiles.
