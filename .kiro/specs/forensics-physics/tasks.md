# Implementation Plan: forensics-physics

## Overview

Build `ml/physics.py`, a CPU-only physics tamper detector, in a single incremental pass that ends with a working `run_physics`, then verify it with a pytest suite on synthetic DICOM. The core module is built grid-by-grid (scaffold → residual/features → scoring → assembly) so each task runs end-to-end on the working grid before the next refines it, task 5 wires the synthetic test suite over the finished contract, and task 6 corrects the scoring against real CT-GAN scans. Helpers (`_lung_mask_full`, `_window_features`, `_robust_z`, `_upsample`, `_to_image`, and for task 6 `_fill_and_dilate`, `_window_tissue_fraction`, `_robust_z_stratified`) are introduced in the task that first needs them, per the design's Components and Interfaces table.

## Tasks

- [x] 1. Scaffold `ml/physics.py` with loading, grids, lung mask, and the empty-scan path
  - Create `ml/physics.py` depending only on numpy, scipy, SimpleITK (_Requirements: 3.1, 3.2_).
  - Define `run_physics(scan_dir: str, threshold: float = 0.8) -> dict` and wrap the body so any Loadable_Scan returns without raising (_Requirements: 1.1, 4.1_).
  - Load the Volume via `ml/data/load.py` `load_series`; keep `image` as the geometry source of truth and `vol = GetArrayFromImage(image)` on the voxel grid (_Requirements: 2.10_).
  - Add `_to_image(arr, ref_image, dtype)` = `GetImageFromArray` + `CopyInformation(ref_image)` and `_upsample(small, out_shape, order)` (`scipy.ndimage.zoom` + crop/pad to exact shape) (_Requirements: 1.8_).
  - Add `_lung_mask_full(vol)`: call `make_patches.lung_mask(vol, step=2)` to get `lungs_work` on the `vol[:, ::2, ::2]` grid, then NN-upsample (order=0) to `lungs_vox` on the voxel grid; return both, reusing the existing lung logic unchanged (_Requirements: 2.10_).
  - Build the working grid `work = vol[:, ::2, ::2].astype(float32)` and `lungs_work`; this is the 2x in-plane downsample the residual/features run on (_Requirements: 3.4_).
  - Implement the no-lung early return: when `lungs_work.sum() == 0`, return all-zero `slice_scores` (length K), empty `suspicious_slices`, all-zero float32 `anomaly` and uint8 `mask`, and the `lungs` image as computed, all with volume geometry via `_to_image` (_Requirements: 4.2, 4.3, 4.4, 4.5_).

- [x] 2. Compute the Residual and the three windowed features on the working grid
  - Compute `resid = work - scipy.ndimage.median_filter(work, size=3)` on the working grid (_Requirements: 2.1, 3.4_).
  - Add `_window_features(resid)`: place 16x16x16 windows on a stride-8 lattice via `numpy.lib.stride_tricks.sliding_window_view`, with window counts `max(1, (L-16)//8 + 1)` so at least one window exists on small axes (_Requirements: 2.2_).
  - For each window compute the Autocorrelation_Feature (lag-1 in-plane autocorrelation, normalized by variance with `eps=1e-6`), the SliceDiff_Feature (mean `|diff along k|`), and the MaxJump_Feature (max of that same slice-diff), all vectorized over the strided view; return the three `(Wk, Wj, Wi)` float32 maps (_Requirements: 2.2_).

- [x] 3. Convert features to a signed robust z-score and combine into the window-grid anomaly
  - Add `_robust_z(feat, lung_win)`: median and MAD over only windows whose centre `(8a+8, 8b+8, 8c+8)` lies inside `lungs_work`; `z = (feat - med) / (1.4826*MAD + eps)` (_Requirements: 2.3_).
  - Apply the sign convention so suspicious is positive: `z_ac = -z(ac)`, `z_sd = -z(sd)`, `z_mj = +z(mj)` (_Requirements: 2.3_).
  - Combine as the weighted mean `s = 0.5*z_ac + 0.3*z_sd + 0.2*z_mj` and map to 0..1 with the logistic `anom_win = 1/(1+exp(-s))` on the window grid (_Requirements: 2.4_).

- [x] 4. Assemble the voxel-grid outputs and the result dict
  - Upsample `anom_win` to the working grid then to the voxel grid with `_upsample` (order=1, zoom factors `(1,2,2)` for the final step), `np.nan_to_num`, and set `anom_vox[~lungs_vox] = 0` (_Requirements: 2.4, 2.5_).
  - Build `anomaly` as float32 0..1 via `_to_image(..., sitkFloat32)` and `slice_scores[k] = float(anom_vox[k].max())` in 0..1, length K, ordered by k (_Requirements: 1.3, 1.5, 2.6_).
  - Build the raw mask `(anom_vox >= threshold) & lungs_vox` as uint8, then drop every connected component below 50 voxels using `scipy.ndimage.label` + `ndimage.sum`; emit `mask` via `_to_image(..., sitkUInt8)` (_Requirements: 1.6, 2.7, 2.8_).
  - Build `lungs` from `lungs_vox` as uint8 via `_to_image(..., sitkUInt8)`, set `suspicious_slices = sorted(k for k in range(K) if mask_clean[k].any())`, and return the five-key dict; `CopyInformation` keeps all three images at volume geometry (_Requirements: 1.2, 1.4, 1.7, 1.8, 2.9_).

- [x] 5. Write the pytest suite in `ml/tests/test_physics.py`
  - [x] 5.1 Build the synthetic fixtures and run `run_physics`
    - Use `write_series` and `phantom` from `ml/tests/synth_dicom.py` to write a small lung phantom, load it with `load_series`, and call `run_physics` once for reuse across tests (_Requirements: 5.1, 5.2_).
  - [x] 5.2 Geometry test (Property 1)
    - Assert `GetSize`, `GetSpacing`, `GetOrigin`, `GetDirection` of `anomaly`, `mask`, `lungs` each equal the loaded volume's (_Requirements: 1.8, 5.3_).
  - [x] 5.3 Contract, ranges, and mask tests (Properties 2, 3, 4, 6)
    - Assert the five keys, `len(slice_scores) == K`, value ranges (slice_scores and anomaly in 0..1 float32, mask/lungs uint8 0/1), `suspicious_slices` sorted-unique-in-range and equal to `[k for k in range(K) if mask[k].any()]`, and every mask component has >= 50 voxels (_Requirements: 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 2.8, 2.9_).
  - [x] 5.4 Empty / no-lung test (Property 8)
    - Build a lung-free series (uniform-HU block or phantom with the lung carve-out removed); assert all-zero `slice_scores`, empty `suspicious_slices`, all-zero `anomaly` and `mask`, and matching geometry (_Requirements: 4.2, 4.3, 4.4, 5.4_).
  - [x] 5.5 Injected-patch detection test (behavioral)
    - Overwrite a small in-lung region (away from the lung boundary) with a low-autocorrelation, slice-smooth patch; assert mean `anomaly` inside the patch exceeds mean `anomaly` in a matched clean in-lung region (_Requirements: 2.2, 2.3, 2.4_).
  - [x] 5.6 Lung confinement test (Property 5)
    - Assert `anomaly` and `mask` are exactly 0 wherever `lungs == 0` (_Requirements: 2.5, 2.7_).
  - [x] 5.7 Document the manual real-data check (non-automated)
    - In a module docstring or skipped test, document running `run_physics("data/ctgan/scans/exp1/4142")` and confirming the injected nodule at `i=381, j=229, k=150` lands on/near a suspicious slice with elevated local anomaly; not run in CI (_Requirements: 5.5_).

- [x] 6. Correct the scoring against real CT-GAN scans (forensics-physics real-data fix)
  - Real-data check on 6 CT-GAN scans (done with Claude Code): injected nodules scored near the lung median because (1) the lung mask excluded solid tissue inside the lungs, so nodules were zeroed, and (2) nodule (tissue) windows were z-scored against air windows. This task fixes both and makes the mask cutoff relative. Measured result: edits rank at the 80-99.7th percentile of lung windows (exp1/4142: 97.8%, exp1/1356: 99.7%); real nodules 79-91% (_Requirements: 6.1, 6.2, 6.3_).
  - [x] 6.1 Include solid tissue inside the lungs in the mask
    - After `make_patches.lung_mask` in `_lung_mask_full`, add `_fill_and_dilate`: fill holes per axial slice with `scipy.ndimage.binary_fill_holes` (2D, so interior solid tissue / nodules stop being holes without sealing the airway across slices) and dilate the filled mask by 2 voxels, so nodules inside the lungs and edits at the lung boundary are scored (_Requirements: 6.1_).
  - [x] 6.2 Stratify the robust z-score into air- and tissue-dominant lung windows
    - Add `_window_tissue_fraction(work)`: per-window fraction of voxels with `HU > -400` on the same stride-8 lattice as the features. Split lung windows into air-dominant (fraction `< 0.2`) and tissue-dominant (`>= 0.2`), compute the median/MAD z-score separately within each stratum (`_robust_z_stratified`), and give every window the z-score from its own stratum; combine as before into the weighted logistic. Add one test pinning the two-stratum behaviour (_Requirements: 6.2_).
  - [x] 6.3 Make the mask cutoff relative with the threshold as a floor
    - Build the mask as `anom_vox >= max(threshold, 99th percentile of anomaly inside the lungs)` (fall back to `threshold` when no in-lung voxels), keeping `threshold` as the floor; change the `run_physics` default `threshold` to `0.5`. Keep existing tests passing (none hard-code the old `0.8`); run `.venv/bin/python -m pytest ml/tests -q` (_Requirements: 6.3_).
  - [x] 6.4 Keep only the 3 strongest mask components
    - Real-scan check (Claude Code) shows the relative mask is too broad (100-170 suspicious slices per scan). Add `_keep_top_components(mask, anom_vox, top=TOP_COMPONENTS=3)`: after `_drop_small_components` (every surviving component already >= 50 voxels), rank components by peak `anom_vox` and keep only the 3 highest, zeroing the rest; `suspicious_slices` then becomes the slices those 3 components touch. Add a test asserting the mask has at most 3 connected components (_Requirements: 6.4_).

## Notes

- Sub-tasks marked with `*` are optional (all test sub-tasks under task 5); core implementation tasks 1-4, 5.1 and all of task 6 are never optional.
- Task 5.7 is a documented manual check only, deliberately not automated against real patient data.
- Tasks are ordered so the module runs end-to-end after task 4; tests in task 5 target the finished contract and the design's Correctness Properties; task 6 is the real-data scoring fix layered on top of the finished module and its tests.
- Each task references the granular requirements and design sections it implements.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2"] },
    { "id": 2, "tasks": ["3"] },
    { "id": 3, "tasks": ["4"] },
    { "id": 4, "tasks": ["5.1"] },
    { "id": 5, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.6", "5.7"] },
    { "id": 6, "tasks": ["6.1"] },
    { "id": 7, "tasks": ["6.2"] },
    { "id": 8, "tasks": ["6.3"] },
    { "id": 9, "tasks": ["6.4"] }
  ]
}
```
