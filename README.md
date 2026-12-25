# CAD-Eval-Harness: Deterministic Verification & Self-Repair Loop for Text-to-CAD

A lightweight **AI-for-Engineering benchmark and agentic evaluation harness** that evaluates LLMs on parametric 3D CAD generation using **CadQuery (OpenCASCADE B-Rep kernel)**, providing deterministic geometric verification (L1–L3) and closed-loop self-repair.

## Architecture

```mermaid
flowchart LR
    A[Engineering Task Prompt] --> B[CAD Skill Prompt]
    B --> C[LLM Code Generator]
    C --> D[Isolated Subprocess Execution]
    D --> E{Deterministic OCCT Verifier}
    E -->|L1: Exec / L2: Topology / L3: BBox & Vol| F[PASS: Export .step]
    E -->|FAIL: Traceback or Dim Diagnostics| G[Structured Feedback]
    G -->|Max 3 Turns| C
```

## Deterministic Evaluation Hierarchy (L1–L3)

Instead of subjective LLM-as-a-judge scoring, every generated CAD script is executed in an isolated sandbox and verified deterministically via OpenCASCADE:

* **L1 (Execution Pass):** Subprocess execution with timeout, zero runtime errors, and valid `.step` export.
* **L2 (Topological Validity):** Single connected solid (`len(solids) == 1`) and watertight B-Rep validity (`solid.isValid()`).
* **L3 (Dimensional Accuracy):** Rotation-invariant sorted bounding box error $\le 2\%$ and exact volume error $\le 2\%$ against CAD ground truth.

## Quantitative Results (`gemini-3.5-flash-lite`)

Evaluated across 6 mechanical & robotics parts spanning 3 difficulty tiers (Easy / Medium / Hard):

| Task ID | Difficulty | Pass@1 (Zero-shot + Skill) | Pass@3 (With Harness) | Turns Used | Key Failure / Repair Event |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `easy_01_hollow_cylinder` | Easy | PASS | PASS | 1 | 0.0% bbox / 0.0% vol error |
| `easy_02_mounting_plate` | Easy | PASS | PASS | 1 | 0.0% bbox / 1.58% vol error |
| `medium_01_l_bracket` | Medium | FAIL | FAIL | 3 | Local workplane origin offset (`Z=25` vs `Z=0`) |
| `medium_02_stepped_flange` | Medium | PASS | PASS | 1 | 0.0% bbox / 1.62% vol error |
| `hard_01_u_clevis` | Hard | FAIL | **PASS** | 2 | Fixed hallucinated `centerPoint` kwarg via traceback |
| `hard_02_sensor_enclosure` | Hard | FAIL | **PASS** | 3 | Fixed inverted boolean cut (`184.85%` $\to$ `0.13%` vol error) |
| **Overall** | **6 Tasks** | **3/6 (50.0%)** | **5/6 (83.3%)** | — | **+33.3% absolute pass rate gain** |

## Observed Engineering Failure Modes

1. **API & Selector Hallucination (L1):** LLMs frequently hallucinate CadQuery API arguments (e.g., `workplane(centerPoint=...)`) or invalid selector strings (`edges("|Y and Z[3]")`). Feeding raw execution tracebacks back into the loop resolves nearly all L1 failures within 1 turn.
2. **Local Workplane Origin Drift (L3):** When creating a workplane on a selected face (e.g., `faces(">X").workplane()`), LLMs often assume the local origin is at global `Z=0` rather than the face centroid, causing through-holes to miss the solid entirely.
3. **Inverted Boolean Cut Direction (L3):** On `hard_02_sensor_enclosure`, Turn 2 extruded a cavity cut in `+Z` into empty air (184.85% volume error). Deterministic volume feedback enabled the model to diagnose the direction error and achieve 0.13% volume error on Turn 3.
4. **Unrequested Decorative Features:** Models occasionally inject unrequested fillets, which can trigger topological crashes or subtle volume drift.

## Quick Start

```bash
conda create -n cad_eval python=3.10 -y
conda activate cad_eval
pip install cadquery google-genai python-dotenv

# 1. Generate deterministic ground truth
python build_benchmark.py

# 2. Run the self-repair evaluation harness
python run_harness.py
```