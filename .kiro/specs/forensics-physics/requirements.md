# Requirements Document

## Introduction

The forensics-physics module (`ml/physics.py`) is a CPU-only, physics-based tamper detector for CT scans. It scores how likely each axial slice has been edited by a generative model (such as the CT-GAN dataset's injected or removed nodules) using the statistics of reconstruction noise, without any trained neural network. The module exposes a single public function, `run_physics`, that loads a DICOM series, locates the lungs, measures residual-noise features in local windows, converts them to a per-slice suspicion score and a voxel mask, and returns both scores and geometry-aligned images. The scores feed the `physics` section of `GET /scans/{id}/integrity`. This is a research demo, not a clinical device.

## Glossary

- **Physics_Module**: The code in `ml/physics.py`, invoked through the `run_physics` function.
- **Scan_Directory**: A filesystem path to a folder of DICOM slices for one CT series, passed as `scan_dir`.
- **Volume**: The CT series loaded as a SimpleITK int16 Hounsfield-unit image with array axes `(k, j, i)`, where `k` is the slice index, sorted by ImagePositionPatient z from bottom to top, per `.kiro/steering/api.md`.
- **Loadable_Scan**: A Scan_Directory from which `ml/data/load.py` `load_series` returns a Volume without raising.
- **Lung_Mask**: A boolean voxel mask of lung regions in the Volume, computed with the lung-detection logic reused from `ml/data/make_patches.py`.
- **Residual**: The Volume minus its 3x3x3 median filter.
- **Feature_Window**: A 16x16x16 voxel window, placed on a stride-8 grid, over which the three Residual features are measured.
- **Autocorrelation_Feature**: Lag-1 in-plane autocorrelation of the Residual in a Feature_Window; lower values indicate tampering (weight 0.5).
- **SliceDiff_Feature**: Mean absolute slice-to-slice difference of the Residual in a Feature_Window; lower values indicate tampering (weight 0.3).
- **MaxJump_Feature**: Maximum slice-to-slice jump of the Residual in a Feature_Window; higher values indicate tampering (weight 0.2).
- **Anomaly_Image**: A SimpleITK float32 image with values in the range 0.0 to 1.0, zero outside the Lung_Mask, giving a per-voxel suspicion score.
- **Mask_Image**: A SimpleITK uint8 image where 1 marks a suspicious voxel and 0 marks all other voxels.
- **Lungs_Image**: A SimpleITK uint8 image where 1 marks a lung voxel, derived from the Lung_Mask.
- **Slice_Scores**: A list of floats in the range 0.0 to 1.0, one per slice of the Volume, ordered by `k`.
- **Suspicious_Slices**: A list of 0-based slice indices `k` drawn from Slice_Scores, sorted ascending.
- **Threshold**: The `threshold` argument to `run_physics`, a float defaulting to 0.5, used as the floor of the suspicious-voxel cutoff (see Requirement 6).

## Requirements

### Requirement 1: Public API and output contract

**User Story:** As a backend developer wiring the integrity endpoint, I want `run_physics` to return a fixed result contract with geometry-aligned images, so that `GET /scans/{id}/integrity` and the NRRD mask download can consume the output directly.

#### Acceptance Criteria

1. THE Physics_Module SHALL expose a function with the signature `run_physics(scan_dir: str, threshold: float = 0.8) -> dict`.
2. THE Physics_Module SHALL return a dict containing the keys `slice_scores`, `suspicious_slices`, `anomaly`, `mask`, and `lungs`.
3. THE Physics_Module SHALL return `slice_scores` as a list of floats in the range 0.0 to 1.0 whose length equals the number of slices in the Volume, ordered by slice index `k` ascending.
4. THE Physics_Module SHALL return `suspicious_slices` as a list of 0-based integer slice indices sorted in ascending order.
5. THE Physics_Module SHALL return `anomaly` as a SimpleITK float32 image with voxel values in the range 0.0 to 1.0.
6. THE Physics_Module SHALL return `mask` as a SimpleITK uint8 image in which the value 1 marks a suspicious voxel and the value 0 marks every other voxel.
7. THE Physics_Module SHALL return `lungs` as a SimpleITK uint8 image in which the value 1 marks a lung voxel.
8. THE Physics_Module SHALL produce `anomaly`, `mask`, and `lungs` with size, spacing, origin, and direction equal to the corresponding properties of the Volume.

### Requirement 2: Physics-based detection method

**User Story:** As a forensics researcher, I want a physics-based detector that scores each slice from residual-noise statistics, so that generatively edited regions in the lungs are flagged without a trained model.

#### Acceptance Criteria

1. THE Physics_Module SHALL compute the Residual as the Volume minus its 3x3x3 median filter.
2. THE Physics_Module SHALL measure the Autocorrelation_Feature, the SliceDiff_Feature, and the MaxJump_Feature in each Feature_Window of size 16x16x16 placed on a stride-8 grid.
3. THE Physics_Module SHALL convert each feature to a robust z-score using the median and median absolute deviation of that feature across the Volume's own lung Feature_Windows, signed so that a suspicious value is positive.
4. THE Physics_Module SHALL combine the three signed z-scores using weights of 0.5 for the Autocorrelation_Feature, 0.3 for the SliceDiff_Feature, and 0.2 for the MaxJump_Feature as a weighted mean, then map the result to the range 0.0 to 1.0 with a logistic function, then upsample the window grid to the voxel grid to form the Anomaly_Image.
5. THE Physics_Module SHALL set the Anomaly_Image to 0.0 at every voxel outside the Lung_Mask.
6. THE Physics_Module SHALL set `slice_scores[k]` to the maximum Anomaly_Image value within slice `k`.
7. THE Physics_Module SHALL mark a voxel in the Mask_Image as 1 WHERE the voxel lies inside the Lung_Mask AND the Anomaly_Image value at the voxel is greater than or equal to the Threshold.
8. THE Physics_Module SHALL remove from the Mask_Image every connected component smaller than 50 voxels.
9. THE Physics_Module SHALL include slice index `k` in `suspicious_slices` WHERE slice `k` contains at least one voxel marked 1 in the Mask_Image.
10. THE Physics_Module SHALL use `ml/data/load.py` `load_series` as the only loader for the Scan_Directory and SHALL reuse the lung-detection logic from `ml/data/make_patches.py` to compute the Lung_Mask.

### Requirement 3: Performance

**User Story:** As a demo operator running on a laptop, I want the detector to finish quickly on CPU, so that the integrity endpoint responds within an acceptable time.

#### Acceptance Criteria

1. THE Physics_Module SHALL run using only CPU computation.
2. THE Physics_Module SHALL depend only on numpy, scipy, and SimpleITK beyond the Python 3.10 standard library.
3. WHEN run_physics processes a 300-slice 512x512 Volume, THE Physics_Module SHALL return a result within 60 seconds.
4. THE Physics_Module SHALL compute the Residual and features on a grid downsampled by a factor of 2 in-plane and upsample the Anomaly_Image to the full voxel grid.

### Requirement 4: Robustness and empty-scan handling

**User Story:** As a backend developer, I want a loadable scan to always produce a valid result even when no lungs are found, so that the integrity endpoint never fails on a scan that loaded successfully.

#### Acceptance Criteria

1. WHEN run_physics is called with a Loadable_Scan, THE Physics_Module SHALL return a result dict without raising an exception.
2. IF a Loadable_Scan contains no detectable lungs, THEN THE Physics_Module SHALL return `slice_scores` with every value equal to 0.0.
3. IF a Loadable_Scan contains no detectable lungs, THEN THE Physics_Module SHALL return `suspicious_slices` as an empty list.
4. IF a Loadable_Scan contains no detectable lungs, THEN THE Physics_Module SHALL return an all-zero Anomaly_Image and an all-zero Mask_Image, each with size, spacing, origin, and direction equal to the Volume.
5. IF a Loadable_Scan contains no detectable lungs, THEN THE Physics_Module SHALL return the Lungs_Image as computed by the lung-detection logic.

### Requirement 6: Scoring injected nodules against a real-data baseline

**User Story:** As a forensics researcher validating on CT-GAN scans, I want injected nodules to score well above the lung background instead of near its median, so that real generative edits are flagged and the mask reflects the few most suspicious voxels per scan.

On CT-GAN scans an injected nodule scored near the lung median for two reasons: the lung mask excluded the solid tissue inside the lungs (nodules were zeroed), and tissue-containing windows were z-scored against air-dominated windows (a nodule looked normal against air). This requirement corrects both and makes the mask cutoff relative to each scan's lung distribution.

#### Acceptance Criteria

1. THE Physics_Module SHALL, after computing the Lung_Mask, fill the holes of each axial slice of the mask with `scipy.ndimage.binary_fill_holes` and dilate the filled mask by 2 voxels, so that solid tissue inside the lungs is included in the Lung_Mask and scored.
2. THE Physics_Module SHALL classify each lung Feature_Window as tissue-dominant WHERE the fraction of its voxels with HU greater than -400 is at least 0.2, and as air-dominant otherwise, and SHALL compute the robust z-score of each feature separately within each stratum, combining the two strata so that every window takes the z-score computed against its own stratum's baseline.
3. THE Physics_Module SHALL mark a voxel in the Mask_Image as 1 WHERE the voxel lies inside the Lung_Mask AND the Anomaly_Image value at the voxel is greater than or equal to the maximum of the Threshold and the 99th percentile of the Anomaly_Image values inside the Lung_Mask, with the Threshold acting as the floor of this cutoff.
4. THE Physics_Module SHALL, after dropping components smaller than 50 voxels, retain in the Mask_Image at most the 3 connected components with the highest peak Anomaly_Image value, zeroing every other component, and SHALL set `suspicious_slices` to the slice indices those retained components touch.

### Requirement 5: Testing

**User Story:** As a developer maintaining the module, I want pytest coverage on synthetic data plus a documented real-data check, so that the contract and detection behavior can be verified without clinical data.

#### Acceptance Criteria

1. THE Physics_Module SHALL be covered by tests in `ml/tests/test_physics.py` executed with pytest.
2. THE test suite SHALL build synthetic DICOM series using the `write_series` and `phantom` helpers in `ml/tests/synth_dicom.py`.
3. THE test suite SHALL verify that `anomaly`, `mask`, and `lungs` match the Volume's size, spacing, origin, and direction.
4. THE test suite SHALL verify that a synthetic scan with no detectable lungs returns all-zero `slice_scores`, an empty `suspicious_slices`, and all-zero `anomaly` and `mask` images.
5. THE test suite SHALL document a manual real-data check against the scan at `data/ctgan/scans/exp1/4142`, whose injected nodule is located at voxel `i=381, j=229, k=150`.
