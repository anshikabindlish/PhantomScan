# Requirements Document

## Introduction

This feature adds the AI stage of the PhantomScan forensics pipeline. A trained MONAI ResNet classifier scores candidate tamper locations drawn from the physics mask and in-lung anomaly peaks, produces a Grad-CAM heat map, and merges the result with the physics mask. The public entry point `analyze(scan_dir)` returns a findings dict and a mask path that conform exactly to `.kiro/steering/api.md`. The physics stage, the training pipeline, and the trained checkpoint are already built and MUST NOT be re-planned; this spec covers only candidate scoring, Grad-CAM, the `analyze` orchestration, a CLI, and tests.

The feature must run on CPU and finish within a fixed time budget, because the hackathon demo scores a full chest CT during a live walkthrough.

## Glossary

- **Analyzer**: The `analyze` function in `ml/analyze.py` that orchestrates physics and AI stages and returns findings plus a mask path.
- **Candidate_Scorer**: The `score_candidates` function in `ml/infer.py` that assigns a tamper probability to each candidate centre.
- **CAM_Builder**: The Grad-CAM component that produces a full-volume heat map and bounding box.
- **CLI**: The `python -m ml.analyze` command-line entry point.
- **Physics_Stage**: The already-built `run_physics` function in `ml/physics.py`.
- **Model**: The trained MONAI ResNet10 classifier loaded from `ml/models/best.pt`.
- **Candidate**: A voxel centre `(i, j, k)` proposed for scoring.
- **Heat_Map**: A full-volume float array of values in the range 0 to 1 produced by the CAM_Builder.
- **Volume**: The CT volume array in Hounsfield units, with a defined size, spacing, origin, and direction.
- **Findings**: The dict returned by the Analyzer, containing the `physics` and `ai` keys defined in `api.md`.
- **Box**: An object `{"i0","j0","k0","i1","j1","k1"}` of 0-based voxel indices, or `null`.
- **AI_Mode**: One of the string values `"off"`, `"experimental"`, or `"ok"` selecting AI behaviour.
- **Crop**: The fixed cube edge length of 64 voxels used for each candidate.
- **k**: The 0-based slice index, with slices sorted by ImagePositionPatient z from bottom to top.

## Requirements

### Requirement 0: Already built (satisfied)

**User Story:** As a maintainer, I want the completed components recorded as done, so that the implementation plan does not re-build them.

#### Acceptance Criteria

1. THE Analyzer SHALL treat the data pipeline modules `ml/data/inventory.py`, `ml/data/make_patches.py`, and `ml/train.py` (MONAI ResNet10 training) as DONE and NOT re-planned.
2. THE Analyzer SHALL treat the trained artifacts `ml/models/best.pt`, `ml/models/metrics.json`, and `ml/models/EVAL.md` (test AUC 0.70 on held-out patients, yielding an AI status of `"experimental"`) as DONE and NOT re-planned.
3. THE Physics_Stage `run_physics(scan_dir, threshold=0.8)`, returning the dict `{slice_scores, suspicious_slices, anomaly, mask, lungs}` (delivered by the forensics-physics spec), SHALL be treated as DONE and NOT re-planned.
4. THE Model checkpoint format `{"arch", "state_dict", "crop": 64, "hu_window": [-1000, 400]}`, built through `ml.train.build_model(arch)` with Hounsfield normalisation through `ml.train.normalise`, SHALL be treated as DONE and NOT re-planned.

### Requirement 1: Candidate scoring

**User Story:** As a forensics engineer, I want each suspicious location scored by the Model, so that physics anomalies are confirmed or rejected by the classifier.

#### Acceptance Criteria

1. WHEN `score_candidates(vol_hu, centres)` is called, THE Candidate_Scorer SHALL return one tamper probability per supplied centre in the same order as the supplied centres.
2. WHEN the Analyzer builds candidate centres, THE Analyzer SHALL use the centroids of the connected components of the Physics_Stage mask together with the top in-lung anomaly peaks.
3. THE Analyzer SHALL limit the candidate set to at most 32 Candidates.
4. THE Analyzer SHALL enforce a minimum separation of 24 voxels between any two retained Candidates.
5. WHEN the Candidate_Scorer extracts the region for a Candidate, THE Candidate_Scorer SHALL use a 64-voxel cube centred on the Candidate and SHALL pad out-of-volume positions with the value -1024.
6. THE Candidate_Scorer SHALL run Model inference on CPU in batches.

### Requirement 2: Grad-CAM heat map and bounding box

**User Story:** As a reviewer, I want a heat map and bounding box for confirmed candidates, so that I can see where the Model believes tampering occurred.

#### Acceptance Criteria

1. WHERE a Candidate has probability greater than or equal to 0.5, THE CAM_Builder SHALL compute a Grad-CAM map using `monai.visualize.GradCAM` with target layer `"layer4"`.
2. WHEN a Candidate Grad-CAM map is produced, THE CAM_Builder SHALL place the 64-voxel map into a full-size Heat_Map by max-merging overlapping voxels.
3. THE CAM_Builder SHALL set the AI score equal to the maximum Candidate probability.
4. IF at least one Candidate has probability greater than or equal to 0.5, THEN THE CAM_Builder SHALL set the Box to the bounding box `{i0, j0, k0, i1, j1, k1}` of the Heat_Map region greater than or equal to 0.5 around the highest-probability Candidate.
5. IF no Candidate has probability greater than or equal to 0.5, THEN THE CAM_Builder SHALL set the Box to `null`.

### Requirement 3: Analyze orchestration

**User Story:** As an API author, I want a single `analyze` function returning findings and a mask path, so that the web layer can serve integrity results per the API contract.

#### Acceptance Criteria

1. WHEN `analyze(scan_dir, ai="experimental", out_dir="ml/out")` is called, THE Analyzer SHALL return a tuple `(findings, mask_path)` where `findings` contains `physics` with `slice_scores` and `suspicious_slices`, and `ai` with `status`, `score`, and `box`, as defined in `api.md`.
2. THE Analyzer SHALL obtain the physics results by calling `ml.physics.run_physics`.
3. WHEN the AI_Mode is `"experimental"` or `"ok"`, THE Analyzer SHALL compute the output mask as the union of the Physics_Stage mask and the Heat_Map region greater than or equal to 0.5.
4. WHEN the AI_Mode is `"off"`, THE Analyzer SHALL return physics-only results, SHALL NOT load the Model, SHALL set the AI score to 0.0, and SHALL set the Box to `null`.
5. IF `ml/models/best.pt` is missing, THEN THE Analyzer SHALL set the AI status to `"off"` and SHALL return findings without raising an error.
6. WHEN the Analyzer writes outputs, THE Analyzer SHALL write `<out_dir>/<scan_id>/mask.nrrd` as a uint8 mask with value 1 for suspicious voxels and with the Volume's exact size, spacing, origin, and direction, and SHALL write `findings.json` in the same directory.
7. THE Analyzer SHALL index slices 0-based and sorted by ImagePositionPatient z from bottom to top, and SHALL express every Box and mask coordinate as voxel indices `(i, j, k)` of the Volume array.

### Requirement 4: Command-line interface

**User Story:** As a demo operator, I want to run analysis from the shell, so that I can score a scan and inspect the findings JSON during the walkthrough.

#### Acceptance Criteria

1. WHEN `python -m ml.analyze <scan_dir>` is invoked, THE CLI SHALL run the Analyzer on the supplied scan directory and SHALL print the Findings as JSON to standard output.
2. WHERE the `--ai` option is supplied with a value of `off`, `experimental`, or `ok`, THE CLI SHALL pass that value as the AI_Mode to the Analyzer.
3. WHERE the `--ai` option is omitted, THE CLI SHALL use the AI_Mode `"experimental"`.

### Requirement 5: Tests on a synthetic series

**User Story:** As a maintainer, I want automated tests on a synthetic DICOM series, so that the API contract and mask geometry stay correct without real patient data.

#### Acceptance Criteria

1. THE test suite in `ml/tests/test_analyze.py` SHALL build a synthetic DICOM series using the helper `ml/tests/synth_dicom.py`.
2. WHEN the Analyzer runs on the synthetic series, THE test suite SHALL assert that the Findings JSON keys match the structure defined in `api.md`.
3. WHEN the Analyzer runs on the synthetic series, THE test suite SHALL assert that the output mask size, spacing, origin, and direction equal those of the Volume.
4. WHEN the Analyzer runs with AI_Mode `"off"`, THE test suite SHALL assert that the Model is never loaded.

### Requirement 6: Performance and validation environment

**User Story:** As a demo operator, I want analysis to finish quickly on CPU, so that the live walkthrough stays within its time slot.

#### Acceptance Criteria

1. WHEN the Analyzer processes a 300-slice scan on CPU, THE Analyzer SHALL complete within 90 seconds.
2. THE test suite and every validation command SHALL run through the interpreter at `.venv/bin/python`.
