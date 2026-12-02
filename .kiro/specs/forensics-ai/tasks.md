# Implementation Plan: forensics-ai

## Overview

Build the AI stage on top of the already-built physics stage, training pipeline, and trained checkpoint (Requirement 0 — do not re-plan `ml/data/inventory.py`, `ml/data/make_patches.py`, `ml/train.py`, `ml/models/best.pt`, `ml/models/metrics.json`, `ml/models/EVAL.md`, `ml/physics.py`, and the existing `ml/tests/synth_dicom.py`). This plan adds candidate scoring and Grad-CAM in `ml/infer.py`, the `analyze` orchestration and CLI in `ml/analyze.py`, and tests in `ml/tests/test_analyze.py`. All validation runs through `.venv/bin/python`.

## Tasks

- [x] 1. Candidate generation and cube extraction in `ml/infer.py`
  - [x] 1.1 Implement candidate generation and cube extraction
    - Add module constants `CROP=64`, `PAD_HU=-1024.0`, `MIN_SEP=24`, `MAX_CANDIDATES=32`, `HEAT_THRESH=0.5`; import `numpy` and `scipy.ndimage` at module top only (no `torch`/`monai` at top level).
    - Implement `candidate_centres(physics)`: label the physics `mask` with `scipy.ndimage.label`, take per-component `center_of_mass` reordered to `(i, j, k)`; add top in-lung anomaly peaks from `anomaly` restricted to `lungs` (non-lung set to 0), scanning at most `8 * MAX_CANDIDATES` descending `argsort` indices.
    - Implement `_dedup_and_cap(scored)`: sort by score descending, greedily keep a centre only if Euclidean `(i, j, k)` distance to every kept centre is `>= MIN_SEP=24`, stopping at `MAX_CANDIDATES=32`.
    - Implement `extract_cube(vol_hu, centre)`: return a fixed `(64, 64, 64)` float32 cube centred on `centre` in `(k, j, i)` array order, filling out-of-volume positions with `PAD_HU=-1024` via per-axis overlap of `[start, start+64)` with `[0, axis_len)`.
    - Validation: `.venv/bin/python -c "import ml.infer"`
    - _Requirements: 1.2, 1.3, 1.4, 1.5_

  - [x] 1.2 Write property tests for candidate generation and cube extraction
    - **Property 2: Anomaly-peak candidates lie inside the lungs** — Validates Requirements 1.2
    - **Property 3: Candidate count is capped** (<= 32) — Validates Requirements 1.3
    - **Property 4: Retained candidates are well separated** (>= 24 voxels) — Validates Requirements 1.4
    - **Property 5: Cube extraction is fixed-size with edge padding** — Validates Requirements 1.5
    - Validation: `.venv/bin/python -m pytest ml/tests/test_analyze.py`

- [x] 2. Candidate scoring in `ml/infer.py`
  - [x] 2.1 Implement `score_candidates`
    - Add `_load_checkpoint(path)` (`torch.load(path, map_location="cpu")`, lazy `torch` import) and `_build_scored_model(ckpt)` (`build_model(ckpt["arch"])`, `load_state_dict(ckpt["state_dict"])`, `eval()`).
    - Implement `score_candidates(vol_hu, centres, ckpt=None)`: return `[]` for empty `centres`; otherwise lazily import `torch` and `ml.train.normalise`, normalise each `extract_cube` result, stack into one `(N, 1, 64, 64, 64)` tensor, run a single batched CPU forward under `torch.no_grad()`, and return `softmax(...)[:, 1]` as one float per centre in input order.
    - Keep all `torch`/`monai`/`ml.train` imports inside the function so `import ml.infer` never loads the deep-learning stack.
    - Acceptance note: a single batched forward with the 32-candidate cap keeps this within the 90s CPU / 300-slice budget (Requirement 6.1).
    - Validation: `.venv/bin/python -c "import ml.infer"`
    - _Requirements: 1.1, 1.6_

  - [x] 2.2 Write property test for scoring order and length
    - **Property 1: Scores match centres in count and order** (float in `[0, 1]`, empty list -> empty list) — Validates Requirements 1.1
    - Validation: `.venv/bin/python -m pytest ml/tests/test_analyze.py`

- [x] 3. Grad-CAM heat map and bounding box in `ml/infer.py`
  - [x] 3.1 Implement `grad_cam_heat` and `heat_box`
    - Implement `grad_cam_heat(vol_hu, centres, probs, ckpt=None)`: start from an all-zero `(K, J, I)` heat map; for candidates with `prob >= HEAT_THRESH=0.5`, lazily import `torch` and `monai.visualize.GradCAM` with `target_layers="layer4"`, compute each CAM, resize to `64^3`, rescale to `[0, 1]`, and max-merge into the full heat map over the in-volume overlap; return the all-zero map when no candidate is confirmed.
    - Implement `heat_box(heat, top_centre)`: within the top candidate's `64^3` cube region, return the tight half-open bounding box `{i0, j0, k0, i1, j1, k1}` of `heat >= 0.5` voxels (inclusive min, exclusive max).
    - Derivation of `ai.score` (max probability, `0.0` when no candidates) and the box/`null` decision is wired in `analyze` (task 4), not inside these helpers.
    - Validation: `.venv/bin/python -c "import ml.infer"`
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5_

  - [x] 3.2 Write property tests for heat map and box
    - **Property 6: Heat-map placement is order-independent max-merge within [0,1]** — Validates Requirements 2.2
    - **Property 7: AI score equals the maximum candidate probability** — Validates Requirements 2.3
    - **Property 8: Box contract follows the 0.5 threshold** — Validates Requirements 2.4, 2.5
    - Validation: `.venv/bin/python -m pytest ml/tests/test_analyze.py`

- [x] 4. `analyze` orchestration in `ml/analyze.py`
  - [x] 4.1 Implement `analyze`
    - Import `json`, `os`, `argparse`, `numpy`, `SimpleITK`, `ml.physics`, `ml.infer`, `ml.data.load` at module top; never import `torch`/`monai`. Add `CKPT_PATH = "ml/models/best.pt"`.
    - Implement `analyze(scan_dir, ai="experimental", out_dir="ml/out", ckpt_path=CKPT_PATH)`: call `run_physics(scan_dir)`, use the physics `mask` image as the geometry carrier, get `vol_hu` via `sitk.GetArrayFromImage`.
    - Set `use_ai = ai in ("experimental", "ok") and os.path.exists(ckpt_path)`. When false (off mode or missing `best.pt`): `status="off"`, `score=0.0`, `box=None`, `heat` all-zero, and never call `_load_checkpoint`/`score_candidates`/`grad_cam_heat` (no torch import, no model load, no error raised).
    - When true: load checkpoint, build centres, score, build heat; `score = max(probs) if probs else 0.0`, `status="experimental"`; set `box = heat_box(...)` only when `max(probs) >= 0.5`, else `None`.
    - Compute `mask_arr = (phys_mask | (heat >= 0.5)).astype(uint8)`, create the mask image, `CopyInformation` from the Volume image for exact size/spacing/origin/direction; write `<out_dir>/<scan_id>/mask.nrrd` and `<out_dir>/<scan_id>/findings.json`; return `(findings, mask_path)` with the `physics`/`ai` structure of `api.md`.
    - Acceptance note: a 300-slice scan must complete within 90s on CPU (Requirement 6.1); the off path must add no `torch`/`monai` import cost.
    - Validation: `.venv/bin/python -c "import ml.analyze"`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7_

  - [x] 4.2 Write example and property tests for `analyze`
    - Synthetic series fixture via `ml/tests/synth_dicom.write_series(phantom(...), ...)` (Requirements 5.1).
    - **Property 9: Off mode is physics-only and model-free** — Validates Requirements 3.4, 3.5, 5.4
    - **Property 10: Findings match the API contract and the mask copies Volume geometry** — Validates Requirements 3.1, 3.3, 3.6, 5.2, 5.3
    - Validation: `.venv/bin/python -m pytest ml/tests/test_analyze.py`

- [x] 5. Command-line interface in `ml/analyze.py`
  - Implement `main(argv=None)` with `argparse`: positional `scan_dir`, `--ai` with choices `off|experimental|ok` defaulting to `experimental`, `--out` defaulting to `ml/out`; call `analyze(scan_dir, ai=args.ai, out_dir=args.out)` and `print(json.dumps(findings, indent=2))`.
  - Add the `if __name__ == "__main__": main()` guard so `python -m ml.analyze` works.
  - Validation: `.venv/bin/python -c "import ml.analyze"` and `.venv/bin/python -m ml.analyze --help`.
  - _Requirements: 4.1, 4.2, 4.3_

- [x] 6. Tests on the synthetic series in `ml/tests/test_analyze.py`
  - Build the synthetic DICOM series with the existing `ml/tests/synth_dicom.py` (`write_series`, `phantom`) at a small shape (e.g. `(40, 96, 96)`) so the suite stays fast (Requirements 5.1).
  - Assert the Findings JSON has exactly the `physics` (`slice_scores`, `suspicious_slices`) and `ai` (`status`, `score`, `box`) keys of `api.md` (Requirements 5.2).
  - Load the written `mask.nrrd` and assert its size, spacing, origin, and direction equal the Volume's, dtype uint8, values in `{0, 1}` (Requirements 5.3).
  - Assert `ai="off"` never loads the Model by monkeypatching `ml.infer._load_checkpoint` and `ml.train.build_model` (and/or `torch.load`) to raise, then asserting `analyze(..., ai="off")` succeeds with `status=="off"`, `score==0.0`, `box is None` and the patched loaders were never called (Requirements 5.4).
  - Add the CLI test invoking `main([...])` and parsing stdout as JSON (Requirements 4.1, 4.2, 4.3).
  - Validation: `.venv/bin/python -m pytest ml/tests/test_analyze.py`.
  - _Requirements: 5.1, 5.2, 5.3, 5.4_

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster hackathon MVP; task 6 is a required top-level test task covering the mandatory `api.md` contract, mask geometry, and off-path guarantees (Requirement 5).
- Requirement 0 components (data pipeline, training, checkpoint, physics stage, `synth_dicom.py`) are already built and are referenced, not re-implemented.
- The 90s CPU / 300-slice performance budget (Requirement 6.1) is captured as acceptance notes on tasks 2.1 and 4.1, validated manually on a real scan rather than in CI.
- Every validation command runs through `.venv/bin/python` (Requirement 6.2).

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "3.1"] },
    { "id": 3, "tasks": ["3.2", "4.1"] },
    { "id": 4, "tasks": ["4.2", "5"] },
    { "id": 5, "tasks": ["6"] }
  ]
}
```
