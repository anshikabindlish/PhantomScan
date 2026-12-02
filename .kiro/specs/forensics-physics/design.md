# Design Document

## Overview

`ml/physics.py` is a CPU-only, physics-based CT tamper detector. It loads a DICOM series through the existing `load_series`, finds the lungs by reusing the logic in `make_patches.lung_mask`, measures three residual-noise features in local 3D windows, converts them to a robust per-voxel suspicion score, and returns per-slice scores plus geometry-aligned SimpleITK images (`anomaly`, `mask`, `lungs`). The single public entry point is `run_physics(scan_dir, threshold=0.5) -> dict`, consumed by the `physics` section of `GET /scans/{id}/integrity` and the mask NRRD download.

The detector never trains or loads a network. The signal it exploits: real CT reconstruction noise is spatially correlated in-plane and continuous across slices, while GAN-injected or GAN-removed tissue tends to be locally smoother (lower in-plane autocorrelation, smaller slice-to-slice residual differences) yet can introduce an abnormal single-slice jump at its boundary.

Dependencies are numpy, scipy, and SimpleITK only, Python 3.10, CPU-only.

### Axes and grids

Three grids are in play. Keeping them straight is the core of the design.

- **Voxel grid** `(K, J, I)` — the full volume as returned by `load_series`, array axes `(k, j, i)`. All returned images live here.
- **Working grid** `(K, J/2, I/2)` — the voxel grid downsampled by 2 in-plane only (`k` kept full). The residual, windows, and features are computed here for the <60 s budget (Req 3.4).
- **Window grid** `(Wk, Wj, Wi)` — one cell per 16³ window placed on a stride-8 lattice over the working grid. Features and the combined anomaly are first assembled at this coarse resolution, then upsampled.

Flow: voxel → (downsample 2x in-plane) → working → (16³ / stride 8) → window grid → features → z-score → weighted logistic → window-grid anomaly → (upsample to working, then to voxel) → zero outside lungs → returned images.

## Architecture

```
run_physics(scan_dir, threshold)
  |
  |-- load_series(scan_dir)                      # ml/data/load.py -> sitk int16 HU, (k,j,i)
  |-- vol = GetArrayFromImage(image)             # voxel grid
  |-- lungs_vox = lung_mask_full(vol)            # bool, voxel grid (see Lung mask below)
  |      |-- no lungs -> empty-scan path -> return all-zero result
  |
  |-- work = vol[:, ::2, ::2].astype(float32)    # working grid
  |-- lungs_work = lungs_vox[:, ::2, ::2]
  |-- resid = work - median_filter(work, size=3) # Residual (Req 2.1)
  |
  |-- feats = window_features(resid)             # 3 arrays on the window grid (Req 2.2)
  |-- z     = robust_z(feats, lungs windows)     # per-feature median/MAD z-score (Req 2.3)
  |-- anom_win = sigmoid(0.5*z_ac + 0.3*z_sd + 0.2*z_mj)   # window grid, 0..1 (Req 2.4)
  |
  |-- anom_work = upsample(anom_win -> working grid)
  |-- anom_vox  = upsample(anom_work -> voxel grid); anom_vox[~lungs_vox] = 0  (Req 2.5)
  |
  |-- assemble: anomaly(float32), mask(uint8), lungs(uint8), slice_scores, suspicious_slices
  |-- CopyInformation(image) on all three images  (Req 1.8)
  |-- return dict
```

## Components and Interfaces

### Public: `run_physics(scan_dir: str, threshold: float = 0.5) -> dict`

Orchestrates the pipeline above and returns the dict contract (Req 1):

```python
{
    "slice_scores": list[float],       # len == K, range 0..1, ordered by k (Req 1.3)
    "suspicious_slices": list[int],    # 0-based k, ascending (Req 1.4)
    "anomaly": sitk.Image,             # float32, 0..1, geometry of volume (Req 1.5, 1.8)
    "mask": sitk.Image,                # uint8, 1=suspicious (Req 1.6, 1.8)
    "lungs": sitk.Image,               # uint8, 1=lung (Req 1.7, 1.8)
}
```

Wraps the body so that any loadable scan returns without raising (Req 4.1); the only exceptions that propagate are load failures from `load_series` (an unloadable scan is out of contract).

### Internal helpers (all private, module-level)

| Helper | Signature | Responsibility |
|---|---|---|
| `_lung_mask_full` | `(vol) -> np.ndarray[bool]` | Lung mask on the full voxel grid, reusing `make_patches.lung_mask` logic, with per-slice hole-fill + dilation (Req 6.1) |
| `_fill_and_dilate` | `(mask, dilate) -> np.ndarray[bool]` | Per-axial-slice `binary_fill_holes` then dilation by `dilate` voxels (Req 6.1) |
| `_window_features` | `(resid) -> tuple[np.ndarray, np.ndarray, np.ndarray]` | The three feature maps on the window grid |
| `_window_tissue_fraction` | `(work) -> np.ndarray` | Per-window fraction of voxels with `HU > -400`, for the air/tissue split (Req 6.2) |
| `_robust_z` | `(feat, baseline_win) -> np.ndarray` | Median/MAD z-score over a given baseline window set |
| `_robust_z_stratified` | `(feat, lung_win, tissue_win) -> np.ndarray` | Robust z-score computed separately per air/tissue stratum (Req 6.2) |
| `_keep_top_components` | `(mask, anom_vox, top) -> np.ndarray` | Keep only the `top` mask components with the highest peak anomaly (Req 6.4) |
| `_upsample` | `(small, out_shape) -> np.ndarray` | Nearest-neighbour / order-1 resize to a target grid |
| `_to_image` | `(arr, ref_image, dtype) -> sitk.Image` | `GetImageFromArray` + `CopyInformation(ref_image)` |

Keeping these as small pure functions makes each one directly unit-testable and keeps `run_physics` a readable orchestration.

## Design decisions

### Lung mask alignment (the key decision)

`make_patches.lung_mask(vol, step=4)` returns a **downsampled and eroded** boolean mask on the `vol[:, ::4, ::4]` grid — it is built for sampling random points, not for voxel-aligned masking. Physics needs a lung mask aligned to the voxel grid (to zero `anomaly` outside the lungs and to build the `lungs` image), and a version aligned to the working grid (to select lung windows for normalization).

**Options considered:**

1. `lung_mask(vol, step=1)` then use directly. The logic runs at full in-plane resolution, so the result is already voxel-aligned with no upsampling artefact. But `ndimage.label` + `binary_erosion` over a full 300×512×512 air mask is the single most expensive call in the module and would blow a large part of the 60 s budget.
2. Run `lung_mask(vol, step=2)` so the mask is produced on **exactly the working grid** (`vol[:, ::2, ::2]`), then nearest-neighbour upsample that working-grid mask to the full voxel grid for the returned `lungs` image.

**Chosen: option 2.** It reuses the existing, trusted lung logic unchanged (air-inside-body, drop border-connected components, keep two largest, erode), produces the working-grid mask the feature normalization needs for free, and keeps the costliest morphology on a grid 4× smaller than option 1. The trade-off is that the `lungs` image is a 2×-in-plane upsample of a step-2 mask rather than a native full-resolution mask: its in-plane boundary is accurate to ~2 voxels. That is acceptable — the mask only gates where anomaly may appear, and the real nodule signal is many voxels across. We therefore define:

```python
def _lung_mask_full(vol):
    lungs_work = lung_mask(vol, step=2)                 # (K, J//2, I//2) bool, reused logic
    lungs_work = _fill_and_dilate(lungs_work)           # per-slice fill + dilate 2 (Req 6.1)
    lungs_vox  = _upsample(lungs_work, vol.shape, order=0) > 0   # NN to (K, J, I)
    return lungs_vox, lungs_work
```

Note `lung_mask` internally erodes by 2 iterations on its own grid; on the step-2 grid that is a slightly larger physical erosion than at step 4, which only makes the physics mask more conservative (fewer false positives near the pleura). Good for a demo.

### Processing grid and upsampling the feature maps

The working grid is `work = vol[:, ::2, ::2]` (Req 3.4). The 16³ window / stride-8 lattice (Req 2.2) is defined on this grid, so each window spans 16 working voxels = 32 original in-plane voxels, 16 slices in `k`.

Window-centre mapping: window `(a, b, c)` on the window grid covers working voxels `[8a : 8a+16, 8b : 8b+16, 8c : 8c+16]`; its centre sits at working coordinate `(8a+8, 8b+8, 8c+8)`. The number of windows along an axis of length `L` is `Wn = max(1, (L - 16)//8 + 1)`.

Two-step upsample from window grid back to voxels:

1. **Window grid → working grid.** Place each window's scalar at its centre on a coarse lattice and interpolate to the working-grid shape. Implemented with `scipy.ndimage.zoom` (order=1, bilinear in-plane and along k) so adjacent windows blend smoothly rather than showing stride-8 blockiness. `zoom` factors are `(K/Wk, (J//2)/Wj, (I//2)/Wi)` with explicit `output` shape via `np.clip`/slice to exact target.
2. **Working grid → voxel grid.** `zoom` by `(1, 2, 2)` (k unchanged, in-plane ×2), order=1 for the float anomaly. The lung mask uses order=0 (nearest) to stay crisp and binary.

Using `zoom` with order 1 avoids the blocky look of pure nearest-neighbour while staying cheap; the exact target shape is enforced by padding/cropping the zoom output to `work.shape` / `vol.shape` so geometry matches precisely (Req 1.8).

### Features (on the working-grid residual `r`)

Each window `W = r[k0:k0+16, j0:j0+16, i0:i0+16]`. All three are computed for every window on the lattice. The vectorized implementation uses a strided/sliding-window view, but the per-window formula is:

**(a) Autocorrelation_Feature — lag-1 in-plane autocorrelation** (weight 0.5, lower ⇒ suspicious)

Correlate each window with itself shifted by one voxel in `i`, averaged over the window, normalized by variance:

```python
a = W[:, :, :-1].ravel()
b = W[:, :, 1:].ravel()
a -= a.mean(); b -= b.mean()
ac = (a * b).sum() / (np.sqrt((a*a).sum() * (b*b).sum()) + eps)   # in [-1, 1]
```

(Optionally average the `i`-shift and the `j`-shift autocorrelation for a more isotropic estimate; `i`-only is sufficient and cheaper.) Real noise is in-plane correlated (`ac` high); GAN-smoothed tissue has lower `ac`.

**(b) SliceDiff_Feature — mean |slice-to-slice difference|** (weight 0.3, lower ⇒ suspicious)

```python
d = np.abs(np.diff(W, axis=0))     # (15, 16, 16)
sd = d.mean()
```

Real residual varies slice to slice; synthesized regions are flatter across `k`, so `sd` is lower.

**(c) MaxJump_Feature — maximum slice-to-slice jump** (weight 0.2, higher ⇒ suspicious)

```python
mj = d.max()                       # reuse d from (b)
```

A GAN edit confined to a slice range produces an abnormally large single jump at its boundary, so `mj` is higher.

**Sign convention after z-scoring.** z-score is `z = (x - median)/(1.4826*MAD + eps)`. We want *suspicious ⇒ positive*:

- (a) and (b): suspicious = **low** value ⇒ use `-z` (flip sign).
- (c): suspicious = **high** value ⇒ use `+z` (no flip).

So the signed contributions are `z_ac = -z(a)`, `z_sd = -z(b)`, `z_mj = +z(c)` (Req 2.3).

### Robust normalization and combination

Per feature, compute the median and MAD over **only the windows whose centre lies inside the lungs** (`lungs_work[8a+8, 8b+8, 8c+8]`), so the baseline reflects lung noise, not air or body wall (Req 2.3):

```python
sel = feat[lung_windows]
med = np.median(sel)
mad = np.median(np.abs(sel - med))
z   = (feat - med) / (1.4826 * mad + eps)
```

Combine with the fixed weights as a weighted mean and map to 0..1 with a logistic (Req 2.4):

```python
s = 0.5 * z_ac + 0.3 * z_sd + 0.2 * z_mj          # weights sum to 1.0
anom_win = 1.0 / (1.0 + np.exp(-s))                # logistic sigmoid -> 0..1
```

`eps = 1e-6`. If a feature's MAD is 0 (degenerate, e.g. a flat phantom), its `z` is 0 everywhere, which neutralizes that feature instead of exploding.

### Real-data corrections (Req 6)

Validation on 6 real CT-GAN scans (run with Claude Code, not in CI) showed injected nodules scoring near the lung median rather than standing out. Two causes, both fixed here, plus a change to how the mask cutoff is chosen:

1. **The lung mask excluded solid tissue inside the lungs.** `make_patches.lung_mask` keeps only the two largest *air* components, so a nodule (solid tissue surrounded by air) is a hole in the mask and gets zeroed before scoring. `_lung_mask_full` now fills each axial slice's holes with `scipy.ndimage.binary_fill_holes` and dilates the result by `DILATE_VOXELS = 2`, so interior solid tissue and edits at the lung boundary fall inside the mask (Req 6.1). The fill is per-slice (2D) because a nodule is a hole within a slice; a 3D fill would also seal the trachea/airway openings across slices.

2. **Tissue windows were z-scored against air windows.** The lung is mostly air parenchyma, so a single pooled median/MAD is an air baseline; a tissue-rich nodule window looks ordinary against it. `_robust_z_stratified` splits lung windows into air-dominant (fraction of voxels with `HU > TISSUE_HU = -400` below `TISSUE_FRACTION = 0.2`) and tissue-dominant (at or above 0.2), computes the median/MAD within each stratum, and gives every window the z-score from its own stratum (Req 6.2). A nodule window is then compared against other tissue windows, where its smoothness stands out. The per-window tissue fraction is measured from the working-grid HU (`work`) on the same stride-8 lattice as the features, via a sliding-window view.

3. **Relative mask cutoff.** Scoring every lung window (now that nodules are in the mask) raises the lung background, so a fixed 0.8 floor over- or under-flags depending on the scan. The cutoff is now `max(threshold, 99th percentile of anomaly inside the lungs)`: the percentile adapts to each scan's lung distribution while `threshold` stays a hard floor (Req 6.3). Its default drops to **0.5**.

Measured effect on the 6 real scans with these changes: edits rank at the 80–99.7th percentile of lung windows (e.g. `exp1/4142`: 97.8%, `exp1/1356`: 99.7%); real (non-injected) nodules land at 79–91%.

### Assembly

On the voxel grid, with `anom_vox` upsampled and `anom_vox[~lungs_vox] = 0` (Req 2.5):

- **anomaly**: `_to_image(anom_vox.astype(float32), image, sitk.sitkFloat32)` (Req 1.5).
- **slice_scores**: `slice_scores[k] = float(anom_vox[k].max())`; all-zero slices (including non-lung slices) give 0.0 (Req 2.6).
- **cutoff**: `cutoff = max(threshold, percentile(anom_vox[lungs_vox], 99))` — the relative mask cutoff (Req 6.3); falls back to `threshold` when no in-lung voxels exist.
- **mask raw**: `(anom_vox >= cutoff) & lungs_vox` as uint8 (Req 2.7, 6.3).
- **component filter**: `lab, n = scipy.ndimage.label(mask_raw)`; `sizes = ndimage.sum(mask_raw, lab, range(1, n+1))`; drop every label with size < 50 voxels (Req 2.8).
- **top-components filter** (Req 6.4): of the surviving components, rank by peak anomaly (`ndimage.maximum(anom_vox, lab, index=...)`) and keep only the `TOP_COMPONENTS = 3` highest, zeroing the rest. Real scans with the relative cutoff alone still flag 100–170 slices; the strongest edits are the few components whose anomaly peaks highest, so keeping the top 3 narrows the mask to those. Result is the final uint8 mask.
- **mask**: `_to_image(mask_clean, image, sitk.sitkUInt8)` (Req 1.6).
- **lungs**: `_to_image(lungs_vox.astype(uint8), image, sitk.sitkUInt8)` (Req 1.7).
- **suspicious_slices**: `sorted(k for k in range(K) if mask_clean[k].any())` — the slices the retained (top-3) components touch (Req 2.9, 6.4).

`CopyInformation(image)` on all three images guarantees size, spacing, origin, direction equal the volume (Req 1.8).

### Empty / no-lung path (Req 4)

If `lungs_work.sum() == 0` (or no lung windows), short-circuit to a geometry-correct zero result without raising (Req 4.1):

```python
zeros_f = np.zeros(vol.shape, np.float32)
zeros_u = np.zeros(vol.shape, np.uint8)
return {
    "slice_scores": [0.0] * vol.shape[0],                       # Req 4.2
    "suspicious_slices": [],                                      # Req 4.3
    "anomaly": _to_image(zeros_f, image, sitk.sitkFloat32),      # Req 4.4
    "mask":    _to_image(zeros_u, image, sitk.sitkUInt8),        # Req 4.4
    "lungs":   _to_image(lungs_vox.astype(np.uint8), image, sitk.sitkUInt8),  # Req 4.5 (as computed)
}
```

`lungs` is whatever the lung logic produced (all-zero when truly no lungs), satisfying "as computed" (Req 4.5).

## Data Models

- **image**: `sitk.Image`, int16 HU, from `load_series`. Source of truth for geometry.
- **vol / work / resid**: `np.ndarray` float32 on voxel / working / working grids. `(k, j, i)`.
- **lungs_vox / lungs_work**: `np.ndarray[bool]`.
- **feat maps** `f_ac, f_sd, f_mj`: `np.ndarray` float32, shape `(Wk, Wj, Wi)` (window grid).
- **anom_win / anom_work / anom_vox**: `np.ndarray` float32 in 0..1 on their respective grids.
- **result dict**: the contract in Req 1.2.

## Error Handling

- **Unloadable scan**: `load_series` raises (e.g. `FileNotFoundError`); this propagates by design — such a scan is not a Loadable_Scan and is out of this module's contract.
- **Loadable but no lungs**: handled by the empty-scan path, never raises (Req 4.1–4.5).
- **Degenerate statistics** (MAD = 0, single window, uniform residual): guarded by `eps` and by `max(1, ...)` window counts; features neutralize to z = 0 rather than NaN/Inf. A final `np.nan_to_num` on `anom_vox` before thresholding is a cheap safety net.
- **Tiny volumes** (fewer than 16 voxels on an axis): window count clamps to 1 on that axis so at least one window always exists; this keeps synthetic test phantoms valid.

## Performance

Target: ≤ 60 s for a 300×512×512 volume on CPU (Req 3.3), numpy/scipy/SimpleITK only (Req 3.1, 3.2).

Working grid is 300×256×256 ≈ 19.7 M voxels (4× smaller in-plane than the 78.6 M voxel full grid).

**Hot spots and mitigations:**

1. **`median_filter(work, size=3)`** — the dominant cost. `scipy.ndimage.median_filter` over 19.7 M voxels with a 3³ footprint is O(voxels × kernel log). Expected a few seconds to low tens of seconds single-threaded; it is the reason the residual runs on the working grid, not the voxel grid (on the full grid it would alone exceed the budget). Kept as `size=3` per Req 2.1.
2. **Windowed features** — the second hot spot. Computed with vectorized numpy over a sliding-window view (`numpy.lib.stride_tricks.sliding_window_view`) plus axis reductions, not a Python loop over windows. With stride 8 there are roughly `38 × 30 × 30 ≈ 34k` windows; `diff`/`mean`/`max` reductions and the lag-1 correlation are all vectorized array ops over the strided view. Expected well under 10 s.
3. **Lung mask** — `lung_mask(vol, step=2)` runs `ndimage.label` + `binary_erosion` on the 300×256×256 air mask: a few seconds (see the lung-mask decision for why step 2, not step 1).
4. **`zoom` upsamples and `ndimage.label` on the mask** — on grids this size, sub-second to a couple of seconds.

Overall expected wall time is comfortably inside 60 s on a laptop CPU, with the median filter as the item to watch. If needed, the only lever is reducing the median-filter cost (it already runs on the 2× grid); no further downsampling is planned because it would coarsen the residual signal.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Output images match volume geometry

For any Loadable_Scan, the `anomaly`, `mask`, and `lungs` images in the result each have size, spacing, origin, and direction equal to the Volume loaded by `load_series`.

**Validates: Requirements 1.8, 3.3 (geometry), 5.3**

### Property 2: Output value ranges and typing hold

For any Loadable_Scan, every value of `slice_scores` lies in 0.0..1.0, `anomaly` voxels lie in 0.0..1.0 as float32, `mask` and `lungs` voxels are each 0 or 1 as uint8, and `len(slice_scores)` equals the number of slices in the Volume.

**Validates: Requirements 1.3, 1.5, 1.6, 1.7**

### Property 3: suspicious_slices is sorted, unique, and in range

For any Loadable_Scan, `suspicious_slices` is a strictly ascending list of 0-based integers, each in `[0, K)`.

**Validates: Requirements 1.4**

### Property 4: suspicious_slices agrees with the mask

For any Loadable_Scan, a slice index `k` is in `suspicious_slices` if and only if slice `k` of `mask` contains at least one voxel equal to 1.

**Validates: Requirements 2.9**

### Property 5: Anomaly and mask are confined to the lungs

For any Loadable_Scan and any voxel outside the Lung_Mask, the `anomaly` value at that voxel is 0.0 and the `mask` value at that voxel is 0.

**Validates: Requirements 2.5, 2.7**

### Property 6: Mask has no small components

For any Loadable_Scan, every connected component of voxels equal to 1 in `mask` has at least 50 voxels.

**Validates: Requirements 2.8**

### Property 7: Loadable scans never raise

For any Loadable_Scan, `run_physics` returns a result dict containing the five contract keys and does not raise.

**Validates: Requirements 1.1, 1.2, 4.1**

### Property 8: No-lung scans return a zeroed, geometry-correct result

For any Loadable_Scan with no detectable lungs, `slice_scores` is all 0.0, `suspicious_slices` is empty, and `anomaly` and `mask` are all-zero images whose geometry matches the Volume.

**Validates: Requirements 4.2, 4.3, 4.4**

## Testing Strategy

Tests live in `ml/tests/test_physics.py`, run with pytest (Req 5.1), and build synthetic DICOM series with `write_series` and `phantom` from `ml/tests/synth_dicom.py` (Req 5.2). No real patient data is used in automated tests.

**Dual approach.** Example/edge-case unit tests pin the contract and specific behaviors; the properties above drive the broader checks. The two phantom fixtures are small (default `phantom` is 40×96×96) so the whole suite runs in seconds.

1. **Geometry (Property 1).** Write a `phantom` series, load it with `load_series`, run `run_physics`, and assert `GetSize`, `GetSpacing`, `GetOrigin`, `GetDirection` of `anomaly`, `mask`, `lungs` each equal the loaded volume's (Req 5.3).
2. **Contract / ranges (Properties 2–4, 6, 7).** On the same result, assert key presence, `len(slice_scores) == K`, value ranges, uint8/float32 dtypes, `suspicious_slices` sorted-unique-in-range and equal to `[k for k in range(K) if mask[k].any()]`, and that every mask component has ≥ 50 voxels.
3. **Empty / no-lung (Property 8, Req 5.4).** Build a series with no lungs — e.g. a uniform-HU block or a solid body ellipse with the lung carve-out removed (a `phantom` variant / constant volume so `lung_mask` finds nothing). Assert all-zero `slice_scores`, empty `suspicious_slices`, all-zero `anomaly` and `mask`, and that geometry still matches.
4. **Injected-patch detection (behavioral).** Start from a `phantom`, then overwrite a small in-lung region with a **low-autocorrelation, slice-smooth patch** (e.g. replace the residual-bearing noise with a near-constant or heavily low-pass value, mimicking a GAN edit): lower in-plane autocorrelation and flatter slice-to-slice differences. Assert the mean `anomaly` inside the injected region is higher than the mean `anomaly` in a matched clean in-lung region (a relative comparison, robust to the exact score scale). Confine the patch away from the lung boundary so the erosion in the lung mask does not clip it.
5. **Confinement (Property 5).** Assert `anomaly` and `mask` are exactly 0 wherever `lungs == 0`.

**Manual real-data check (Req 5.5).** Documented, not run in CI: execute `run_physics("data/ctgan/scans/exp1/4142")` and confirm the injected nodule at voxel `i=381, j=229, k=150` falls on or near a suspicious slice — i.e. `k=150` appears in (or is adjacent to) `suspicious_slices`, and the `anomaly` in a small neighbourhood of `(i=381, j=229, k=150)` is elevated relative to the lung background. The scan path is present in the workspace at `data/ctgan/scans/exp1/4142`.
