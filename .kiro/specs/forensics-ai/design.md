# Design Document

## Overview

This design adds the AI stage of the PhantomScan forensics pipeline. The physics stage, the training pipeline, and the trained checkpoint `ml/models/best.pt` are already built (Requirement 0) and are consumed, not re-planned.

The AI stage draws candidate tamper locations from the physics mask and in-lung anomaly peaks, scores each candidate with the trained MONAI ResNet10 classifier on CPU, builds a Grad-CAM heat map for confirmed candidates, merges the heat with the physics mask, and writes a geometry-aligned `mask.nrrd` plus a `findings.json` that conforms exactly to `.kiro/steering/api.md`.

Two public surfaces are added:

- `ml/analyze.py` — `analyze(scan_dir, ai="experimental", out_dir="ml/out") -> (findings, mask_path)` plus a `python -m ml.analyze` CLI.
- `ml/infer.py` — candidate generation, `score_candidates`, and Grad-CAM heat-map helpers.

The design language is Python 3.10, matching the existing `ml/` package (`numpy`, `scipy`, `SimpleITK`, `torch`, `monai`, `pydicom`).

### Design goals and constraints

- **CPU and time budget.** A 300-slice scan must finish within 90 seconds on CPU (Requirement 6.1). The candidate set is capped at 32 and each forward pass runs a single batched `(N, 1, 64, 64, 64)` tensor, keeping the model cost bounded regardless of volume size.
- **Lazy heavy imports.** `torch` and `monai` are expensive to import. The `ai="off"` path must never import them or touch the model (Requirements 3.4, 5.4), so `import torch` / `import monai` live inside the functions that score and build Grad-CAM, never at module top level.
- **Geometry is sacred.** The output mask must copy the Volume's size, spacing, origin, and direction exactly (Requirement 3.6). The SimpleITK image from `ml.data.load.load_series` is the single geometry source of truth; the mask image copies its information via `CopyInformation`.
- **Index convention.** Slices are 0-based, sorted by ImagePositionPatient z bottom-to-top, as `load_series` already guarantees. Arrays are `(K, J, I)`; voxel indices are `(i, j, k)`, so array indexing is `arr[k, j, i]`.

## Architecture

```
                    analyze(scan_dir, ai, out_dir)        [ml/analyze.py]
                               |
             +-----------------+------------------------------+
             |                                                |
   ml.physics.run_physics(scan_dir)                   ai in {experimental, ok}
   -> {slice_scores, suspicious_slices,                      |  and best.pt present
       anomaly, mask, lungs}                                 |
             |                                        +-------+---------------------+
             | (geometry: the sitk Volume)            |                             |
             v                                 candidate_centres()           lazy import torch, monai
        slice_scores / suspicious_slices       (physics mask + anomaly        build_model(ckpt["arch"])
             |                                   peaks, in lungs)             load_state_dict, eval
             |                                        |                             |
             |                                 score_candidates(vol_hu, centres) ---+
             |                                        | probs                       |
             |                                 grad_cam_heat(... probs>=0.5) -------+
             |                                        | heat (K,J,I) in [0,1]
             v                                        v
        findings.physics                        findings.ai {status, score, box}
             |                                        |
             +------------------> mask = physics.mask OR (heat >= 0.5) <------------+
                                            |
                                  write <out_dir>/<scan_id>/mask.nrrd  (copy Volume geometry)
                                  write <out_dir>/<scan_id>/findings.json
                                            |
                                  return (findings, mask_path)
```

When `ai == "off"` or `best.pt` is absent, the right-hand branch is skipped entirely: no candidate generation, no `torch`/`monai` import, `heat` is an all-zero `(K, J, I)` array, `status = "off"`, `score = 0.0`, `box = None`, and the mask is the physics mask alone.

## Module Layout

### `ml/infer.py`

Pure AI inference helpers. Imports `numpy`, `scipy.ndimage` at module top; imports `torch` and `monai` **lazily inside functions** so that merely importing `ml.infer` does not pull in the deep-learning stack.

| Symbol | Signature | Responsibility |
| --- | --- | --- |
| `CROP` | `int = 64` | Cube edge, mirrors `ml.train.CROP`. Source of truth is the checkpoint `crop`. |
| `PAD_HU` | `float = -1024.0` | Out-of-volume fill value. |
| `MIN_SEP` | `int = 24` | Minimum voxel separation between retained candidates. |
| `MAX_CANDIDATES` | `int = 32` | Candidate cap. |
| `HEAT_THRESH` | `float = 0.5` | Heat-map and box threshold. |
| `candidate_centres(physics)` | `(physics: dict) -> list[tuple[int,int,int]]` | Build `(i, j, k)` centres from the physics mask components and in-lung anomaly peaks; dedup and cap. |
| `extract_cube(vol_hu, centre)` | `(np.ndarray, tuple) -> np.ndarray` | Extract the 64³ cube centred on `centre`, padding with `PAD_HU`. |
| `score_candidates(vol_hu, centres, ckpt=None)` | `(np.ndarray, list, dict\|None) -> list[float]` | Normalise, stack, batched CPU forward, softmax channel 1. |
| `grad_cam_heat(vol_hu, centres, probs, ckpt=None)` | `-> np.ndarray` | Full `(K, J, I)` float heat map, max-merged, in `[0, 1]`. |
| `heat_box(heat, top_centre)` | `(np.ndarray, tuple) -> dict \| None` | Bounding box of `heat >= HEAT_THRESH` within the top candidate cube. |
| `_load_checkpoint(path)` | `(str) -> dict` | `torch.load(path, map_location="cpu")`; lazy `torch` import. |
| `_build_scored_model(ckpt)` | `(dict) -> torch.nn.Module` | `build_model(ckpt["arch"])`, `load_state_dict`, `eval()`. |

### `ml/analyze.py`

Orchestration and CLI. Imports `json`, `os`, `argparse`, `numpy`, `SimpleITK`, `ml.physics`, `ml.infer`, `ml.data.load` at module top. **Never imports `torch` or `monai`**; the AI branch calls into `ml.infer`, which imports them lazily only when scoring runs.

| Symbol | Signature | Responsibility |
| --- | --- | --- |
| `CKPT_PATH` | `str = "ml/models/best.pt"` | Default checkpoint location. |
| `analyze(scan_dir, ai="experimental", out_dir="ml/out", ckpt_path=CKPT_PATH)` | `-> (dict, str)` | Full orchestration; returns findings and mask path. |
| `main(argv=None)` | `-> None` | `argparse` CLI; prints `json.dumps(findings, indent=2)`. |

### `ml/tests/test_analyze.py`

Pytest module. Builds a small synthetic DICOM series via the existing `ml/tests/synth_dicom.py` helper, runs `analyze`, and asserts the API contract, mask geometry, and the `ai="off"` no-load guarantee.

### `ml/tests/synth_dicom.py` (already present — reused)

The physics spec already delivered this helper. It exposes `write_series(hu, out_dir, ...)` (writes a geometry-correct DICOM series with deliberately shuffled filenames and reversed `InstanceNumber` to exercise z-sorting) and `phantom(shape, ...)` (a body-ellipse-with-two-lungs HU volume). This spec adds no new helper; `test_analyze.py` imports `write_series` and `phantom` from it.

## Components and Interfaces

### Candidate generation — `candidate_centres(physics)`

Builds the list of `(i, j, k)` voxel centres to score (Requirements 1.2, 1.3, 1.4). Inputs are the physics dict's `mask` (SimpleITK uint8), `anomaly` (SimpleITK float), and `lungs` (SimpleITK uint8); arrays are obtained with `sitk.GetArrayFromImage`, giving `(K, J, I)`.

Two candidate sources, both producing `(i, j, k)` centres with an attached score for the greedy dedup:

1. **Physics-mask component centroids.** Label the physics mask with `scipy.ndimage.label`; take `scipy.ndimage.center_of_mass` per component, rounded to int `(k, j, i)` then reordered to `(i, j, k)`. Score = mean anomaly over the component (used only for ranking).
2. **Top in-lung anomaly peaks.** From the `anomaly` array restricted to `lungs` (set non-lung voxels to 0), take the highest-value voxels as peak candidates. Score = the anomaly value at the peak. Only in-lung voxels qualify.

```
def candidate_centres(physics):
    mask   = arr(physics["mask"]).astype(bool)      # (K, J, I)
    anom   = arr(physics["anomaly"]).astype(float)
    lungs  = arr(physics["lungs"]).astype(bool)

    scored = []                                      # list[(score, (i,j,k))]

    # (1) connected-component centroids of the physics mask
    lab, n = ndimage.label(mask)
    if n:
        coms = ndimage.center_of_mass(mask, lab, index=range(1, n + 1))
        for (k, j, i) in coms:
            c = (int(round(i)), int(round(j)), int(round(k)))
            scored.append((float(anom[c[2], c[1], c[0]]), c))

    # (2) top in-lung anomaly peaks
    anom_in = np.where(lungs, anom, 0.0)
    flat = np.argsort(anom_in, axis=None)[::-1]      # descending
    for idx in flat[: 8 * MAX_CANDIDATES]:           # bounded scan
        k, j, i = np.unravel_index(idx, anom_in.shape)
        if anom_in[k, j, i] <= 0:
            break
        scored.append((float(anom_in[k, j, i]), (int(i), int(j), int(k))))

    return _dedup_and_cap(scored)                    # greedy by score
```

**Dedup and cap (Requirements 1.3, 1.4).** Sort candidates by score descending, then greedily accept a candidate only if it is at least `MIN_SEP = 24` voxels from every already-accepted centre (Euclidean distance over `(i, j, k)`), stopping once `MAX_CANDIDATES = 32` are accepted. Greedy-by-score keeps the strongest candidate in any dense cluster.

```
def _dedup_and_cap(scored):
    scored.sort(key=lambda t: t[0], reverse=True)
    kept = []
    for _, c in scored:
        if all(_dist(c, k) >= MIN_SEP for k in kept):
            kept.append(c)
            if len(kept) >= MAX_CANDIDATES:
                break
    return kept
```

### Cube extraction — `extract_cube(vol_hu, centre)`

Extracts the fixed 64³ cube centred on a candidate, padding out-of-volume positions with `-1024` (Requirement 1.5). The cube spans `[c - 32, c + 32)` per axis in `(k, j, i)` array order. Edge and corner centres yield a cube that is partly outside the volume; those positions are filled with `PAD_HU` rather than clipped, so every cube is exactly 64³.

```
def extract_cube(vol_hu, centre):
    i, j, k = centre
    cube = np.full((CROP, CROP, CROP), PAD_HU, dtype=np.float32)
    half = CROP // 2
    lo = [k - half, j - half, i - half]              # (k, j, i) array order
    for ax, (start, size) in enumerate(zip(lo, vol_hu.shape)):
        # overlap of [start, start+64) with [0, size)
        ...
    cube[dst] = vol_hu[src]                           # copy the in-volume overlap
    return cube
```

The in-volume overlap is computed per axis as the intersection of `[start, start + 64)` with `[0, axis_len)`; the destination slice into the padded cube is offset by `max(0, -start)`. This guarantees `cube.shape == (64, 64, 64)` for any centre.

### Scoring — `score_candidates(vol_hu, centres, ckpt=None)`

Assigns one tamper probability per centre, in input order (Requirement 1.1), on CPU in a single batch (Requirement 1.6).

```
def score_candidates(vol_hu, centres, ckpt=None):
    if not centres:
        return []
    import torch
    from ml.train import normalise
    ckpt = ckpt or _load_checkpoint(CKPT_PATH)
    model = _build_scored_model(ckpt)                # built once
    cubes = [normalise(extract_cube(vol_hu, c)) for c in centres]
    x = torch.from_numpy(np.stack(cubes)[:, None])   # (N, 1, 64, 64, 64)
    with torch.no_grad():
        logits = model(x)                            # batched CPU forward
        probs = torch.softmax(logits, dim=1)[:, 1]   # channel 1 = tampered
    return [float(p) for p in probs]
```

- Normalisation reuses `ml.train.normalise` (the exact lung-window `[-1000, 400]` mapping the model was trained with), so inference matches training.
- The model is built once via `build_model(ckpt["arch"])`, loaded with `ckpt["state_dict"]`, set to `eval()`, and run under `torch.no_grad()`.
- A single stacked tensor keeps the forward pass to one batched call; with at most 32 candidates this fits comfortably in CPU memory and the time budget. For very large candidate counts the stack could be chunked, but the cap of 32 makes a single batch sufficient.
- `torch` and `ml.train` are imported **inside** the function, so `import ml.infer` alone never loads `torch`.

### Grad-CAM heat map — `grad_cam_heat(vol_hu, centres, probs, ckpt=None)`

Builds a full-volume heat map from Grad-CAM activations of the confirmed candidates (Requirements 2.1, 2.2).

```
def grad_cam_heat(vol_hu, centres, probs, ckpt=None):
    heat = np.zeros(vol_hu.shape, dtype=np.float32)  # (K, J, I)
    confirmed = [(c, p) for c, p in zip(centres, probs) if p >= HEAT_THRESH]
    if not confirmed:
        return heat
    import torch
    from monai.visualize import GradCAM
    from ml.train import normalise
    ckpt = ckpt or _load_checkpoint(CKPT_PATH)
    model = _build_scored_model(ckpt)
    cam = GradCAM(nn_module=model, target_layers="layer4")
    for centre, _ in confirmed:
        cube = normalise(extract_cube(vol_hu, centre))
        x = torch.from_numpy(cube[None, None])       # (1, 1, 64, 64, 64)
        m = cam(x)                                   # (1, 1, d, d, d)
        m = _resize_to_cube(m, CROP)                 # -> (64, 64, 64), float
        m = _norm01(m)                               # rescale to [0, 1]
        _max_merge_into(heat, m, centre)             # element-wise max placement
    return heat
```

- **Target layer.** `GradCAM(nn_module=model, target_layers="layer4")` — the last residual stage of the MONAI ResNet (Requirement 2.1).
- **Only confirmed candidates.** Grad-CAM is computed only for candidates with `prob >= 0.5` (Requirement 2.1); others contribute nothing to the heat map.
- **Resize and normalise.** The CAM is resized to 64³ and rescaled to `[0, 1]` per cube before placement.
- **Max-merge placement (Requirement 2.2).** The 64³ CAM is written into the full heat map at the candidate's cube location via element-wise maximum over the in-volume overlap (same overlap arithmetic as `extract_cube`). Max-merge is order-independent, so overlapping candidates produce a deterministic heat map regardless of iteration order, and every heat value stays in `[0, 1]`.
- Both `torch` and `monai.visualize` are imported lazily inside the function.

### Bounding box — `heat_box(heat, top_centre)`

Computes the AI box from the heat map (Requirements 2.4, 2.5).

- The **top candidate** is the one with the highest probability. `heat_box` restricts attention to that candidate's 64³ cube region of the full heat map.
- Within that cube region, find all voxels with `heat >= HEAT_THRESH (0.5)` and take their bounding box.
- **Index convention (stated explicitly).** The box is `{i0, j0, k0, i1, j1, k1}` where `(i0, j0, k0)` are the **inclusive** minimum voxel indices and `(i1, j1, k1)` are the **exclusive** maximum indices (half-open, like Python slices). So the suspicious region is `heat[k0:k1, j0:j1, i0:i1] >= 0.5`, and its voxel extent along each axis is `i1 - i0`, `j1 - j0`, `k1 - k0`.
- If no candidate has `prob >= 0.5`, `grad_cam_heat` returns an all-zero heat map and the box is `None` (Requirement 2.5). `analyze` enforces this by only computing a box when at least one probability is `>= 0.5`.

### AI score

`ai.score = max(probs)` over all candidates, or `0.0` when there are no candidates (Requirement 2.3). Computed in `analyze`, not inside the helpers, so the score reflects the full candidate set even when none reach the heat threshold.

## Orchestration — `analyze(scan_dir, ai, out_dir, ckpt_path)`

```
def analyze(scan_dir, ai="experimental", out_dir="ml/out", ckpt_path=CKPT_PATH):
    physics = run_physics(scan_dir)                  # geometry source of truth
    image   = physics_volume_image(physics)          # sitk image carrying geometry
    vol_hu  = sitk.GetArrayFromImage(image)          # (K, J, I)
    K       = vol_hu.shape[0]

    phys_mask = sitk.GetArrayFromImage(physics["mask"]).astype(bool)

    use_ai = ai in ("experimental", "ok") and os.path.exists(ckpt_path)

    if not use_ai:
        status, score, box = "off", 0.0, None
        heat = np.zeros(vol_hu.shape, dtype=np.float32)   # no torch/monai import
    else:
        ckpt    = _load_checkpoint(ckpt_path)             # lazy torch import here
        centres = candidate_centres(physics)
        probs   = score_candidates(vol_hu, centres, ckpt)
        heat    = grad_cam_heat(vol_hu, centres, probs, ckpt)
        score   = max(probs) if probs else 0.0
        status  = "experimental"                          # checkpoint present
        if probs and max(probs) >= HEAT_THRESH:
            top = centres[int(np.argmax(probs))]
            box = heat_box(heat, top)
        else:
            box = None

    mask_arr = (phys_mask | (heat >= HEAT_THRESH)).astype(np.uint8)   # union
    mask_img = sitk.GetImageFromArray(mask_arr)
    mask_img.CopyInformation(image)                       # exact geometry copy

    scan_id   = os.path.basename(os.path.normpath(scan_dir))
    dest      = os.path.join(out_dir, scan_id)
    mask_path = os.path.join(dest, "mask.nrrd")
    save_nrrd(mask_img, mask_path)

    findings = {
        "physics": {
            "slice_scores":      physics["slice_scores"],
            "suspicious_slices": physics["suspicious_slices"],
        },
        "ai": {"status": status, "score": float(score), "box": box},
    }
    write_json(os.path.join(dest, "findings.json"), findings)
    return findings, mask_path
```

Key decisions and how they map to requirements:

- **Status derivation (Requirements 0.2, 3.4, 3.5).** The checkpoint ships with test AUC 0.70, which maps to `"experimental"`. So when the model is used, status is `"experimental"`. When `ai == "off"` **or** `best.pt` is missing, status is `"off"`. (The `"ok"` enum value is accepted as an input mode meaning "use the model"; the status the Analyzer reports is governed by checkpoint quality, hence `"experimental"`, not by the input mode.)
- **Off / missing-checkpoint path (Requirements 3.4, 3.5, 5.4).** `use_ai` is false when `ai == "off"` or the checkpoint file is absent. In that branch the code never calls `_load_checkpoint`, `score_candidates`, or `grad_cam_heat`, so `torch`/`monai` are never imported and the model is never loaded. A missing checkpoint therefore degrades to physics-only output without raising.
- **Mask union (Requirement 3.3).** The output mask is `phys_mask OR (heat >= 0.5)`, cast to uint8. In the off path `heat` is all zeros, so the mask is exactly the physics mask.
- **Geometry (Requirements 3.6, 3.7).** The mask image is created from the array and `CopyInformation(image)` copies size, spacing, origin, and direction from the Volume image that `run_physics` loaded. `save_nrrd` (from `ml.data.load`) writes compressed NRRD. Because `(K, J, I)` and the geometry come straight from `load_series`, the 0-based bottom-to-top k ordering and `(i, j, k)` voxel indexing hold automatically.
- **`scan_id`.** Derived from the basename of `scan_dir` (normalised to drop any trailing separator). Outputs land in `<out_dir>/<scan_id>/`.
- **Obtaining the Volume image.** `run_physics` returns geometry-aligned images but not the raw Volume image directly. The Analyzer re-loads geometry from the physics result's images (e.g. the `mask` image carries the Volume's size/spacing/origin/direction), or calls `ml.data.load.load_series(scan_dir)` once to get the canonical image; either yields identical geometry since physics images are built by `CopyInformation` from that same load. The design uses the physics `mask` image as the geometry carrier to avoid a second DICOM read.

## Command-Line Interface

`python -m ml.analyze <scan_dir> [--ai {off,experimental,ok}] [--out ml/out]` (Requirement 4).

```
def main(argv=None):
    ap = argparse.ArgumentParser(prog="ml.analyze")
    ap.add_argument("scan_dir")
    ap.add_argument("--ai", choices=["off", "experimental", "ok"], default="experimental")
    ap.add_argument("--out", default="ml/out")
    args = ap.parse_args(argv)
    findings, _ = analyze(args.scan_dir, ai=args.ai, out_dir=args.out)
    print(json.dumps(findings, indent=2))
```

- Positional `scan_dir` is the series directory (Requirement 4.1).
- `--ai` accepts `off`, `experimental`, `ok` and is passed through as the AI mode (Requirement 4.2); default `experimental` (Requirement 4.3).
- The findings dict is printed as indented JSON to stdout.

## Data Models

### Findings dict (returned, and written to `findings.json`)

```json
{
  "physics": { "slice_scores": [float, ...], "suspicious_slices": [int, ...] },
  "ai": {
    "status": "experimental" | "off",
    "score": 0.0,
    "box": { "i0": int, "j0": int, "k0": int, "i1": int, "j1": int, "k1": int }
  }
}
```

`ai.box` is `null` when no candidate reaches 0.5. `physics.slice_scores` has length `K`; `physics.suspicious_slices` is an ascending list of k indices. This matches the `physics` and `ai` blocks of `.kiro/steering/api.md` exactly.

### Checkpoint dict (`ml/models/best.pt`, consumed read-only)

```json
{ "arch": "resnet10", "state_dict": { ... }, "crop": 64, "hu_window": [-1000.0, 400.0] }
```

Loaded with `torch.load(path, map_location="cpu")`. `arch` drives `build_model`; `crop` confirms the 64³ cube; `hu_window` confirms the normalisation window (already encoded in `ml.train.normalise`).

### Candidate

An `(i, j, k)` tuple of 0-based voxel indices into the `(K, J, I)` array (indexed `arr[k, j, i]`).

### Mask image (`mask.nrrd`)

uint8 SimpleITK image, value 1 = suspicious voxel, with the Volume's exact size, spacing, origin, and direction.

## Error Handling

- **Missing checkpoint (Requirement 3.5).** `os.path.exists(ckpt_path)` is false → `use_ai` is false → physics-only findings with `status = "off"`, `score = 0.0`, `box = None`; no exception.
- **`ai == "off"` (Requirement 3.4).** Same off branch; additionally guarantees `torch`/`monai` are never imported.
- **No candidates.** `candidate_centres` returns `[]`; `score_candidates` returns `[]`; `score = 0.0`; `grad_cam_heat` returns an all-zero heat map; `box = None`.
- **Degenerate physics result.** `run_physics` already guarantees a complete, geometry-correct dict for any loadable scan (including the empty-lung zero result), so the Analyzer always receives valid `mask`/`anomaly`/`lungs` images.
- **Unloadable scan.** `load_series` raises `FileNotFoundError` for a directory with no DICOM slices; this propagates by design (an unloadable scan is out of contract), matching the physics stage's behaviour.
- **Output directory.** `save_nrrd` and the findings writer create `<out_dir>/<scan_id>/` as needed.

## Performance

- Candidate count is capped at 32; each candidate is a 64³ cube. A single `(N≤32, 1, 64, 64, 64)` float32 tensor is well under typical CPU memory and runs one batched forward.
- Grad-CAM runs only for confirmed candidates (`prob >= 0.5`), bounding backward passes to the confirmed subset.
- The dominant pipeline cost is the physics stage itself; the AI stage adds a bounded number of forward passes plus a few Grad-CAM backward passes, keeping a 300-slice scan within the 90-second CPU budget (Requirement 6.1).
- The anomaly-peak scan is bounded (`argsort` once, then inspect at most `8 × MAX_CANDIDATES` top indices) rather than iterating the whole volume.

## Testing Strategy

Both example-based and property-based tests run through `.venv/bin/python` (Requirement 6.2). Tests use a **small** synthetic volume (e.g. `phantom(shape=(40, 96, 96))`) so the suite stays fast while still exercising geometry, the API contract, and the off-path guarantee. The 90-second budget (Requirement 6.1) is a production target validated manually on a real 300-slice scan, not in CI.

### Example and edge-case tests (`ml/tests/test_analyze.py`)

- **Synthetic series fixture (Requirement 5.1).** Build a DICOM series with `synth_dicom.write_series(phantom(...), tmp_path, ...)`. The helper shuffles filenames and reverses `InstanceNumber`, so passing these assertions also confirms correct z-sorting.
- **API contract (Requirements 3.1, 5.2).** Run `analyze` for each `ai` mode; assert `findings` has exactly `{"physics": {"slice_scores", "suspicious_slices"}, "ai": {"status", "score", "box"}}`, with the right value types, and that a mask path string is returned.
- **Mask geometry (Requirements 3.6, 5.3).** Load the written `mask.nrrd`; assert its `GetSize`, `GetSpacing`, `GetOrigin`, and `GetDirection` equal the Volume image's, dtype is uint8, and values are in `{0, 1}`.
- **`ai="off"` never loads the model (Requirements 3.4, 5.4).** Monkeypatch both `ml.infer._load_checkpoint` and `ml.train.build_model` (and/or `torch.load`) to raise if called; run `analyze(..., ai="off")`; assert it succeeds, `status == "off"`, `score == 0.0`, `box is None`, and the patched loaders were never invoked.
- **Missing checkpoint (Requirement 3.5).** Call `analyze(..., ckpt_path="does/not/exist.pt")`; assert `status == "off"` and no exception.
- **Grad-CAM gating (Requirement 2.1).** With probabilities forced via a patched `score_candidates`, assert a CAM contributes to the heat map only for candidates `>= 0.5`.
- **CLI (Requirements 4.1, 4.2, 4.3).** Invoke `main([...])`, capture stdout, assert it parses as JSON with the expected keys; assert `--ai off` yields `status == "off"` and that omitting `--ai` uses the experimental path.

### Property tests

Minimum 100 iterations per property. Each test is tagged **Feature: forensics-ai, Property {n}: {property text}** and references its design property. Random generators produce small `(K, J, I)` HU volumes, physics-like `mask`/`anomaly`/`lungs` arrays, candidate lists (including the empty list), and heat maps. Expensive model forwards are avoided where a property concerns pure geometry/aggregation by patching `score_candidates`/`grad_cam_heat` with deterministic stand-ins; properties about the real model (none require it) are not needed because every listed property is about construction, aggregation, or geometry.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Scores match centres in count and order

*For any* volume and *any* list of candidate centres, `score_candidates` returns a list of the same length, where element `n` is the probability (a float in `[0, 1]`) for centre `n`; the empty centre list yields the empty score list.

**Validates: Requirements 1.1**

### Property 2: Anomaly-peak candidates lie inside the lungs

*For any* physics result, every candidate centre produced from the anomaly-peak source lies at a voxel where the lungs mask is set.

**Validates: Requirements 1.2**

### Property 3: Candidate count is capped

*For any* physics result, `candidate_centres` returns at most 32 centres.

**Validates: Requirements 1.3**

### Property 4: Retained candidates are well separated

*For any* physics result, every pair of returned candidate centres is at least 24 voxels apart.

**Validates: Requirements 1.4**

### Property 5: Cube extraction is fixed-size with edge padding

*For any* volume and *any* centre (including centres at or beyond the volume edges), `extract_cube` returns an array of shape `(64, 64, 64)` in which every position mapping outside the volume equals `-1024` and every in-volume position equals the corresponding Volume voxel.

**Validates: Requirements 1.5**

### Property 6: Heat-map placement is order-independent max-merge within [0,1]

*For any* collection of per-candidate 64³ CAM cubes (each in `[0, 1]`), the full heat map produced by placing them is, at every voxel, the maximum over all cubes covering that voxel; the map stays within `[0, 1]`, and placing the cubes in any order yields the same heat map.

**Validates: Requirements 2.2**

### Property 7: AI score equals the maximum candidate probability

*For any* list of candidate probabilities, the reported `ai.score` equals their maximum, and equals `0.0` when there are no candidates.

**Validates: Requirements 2.3**

### Property 8: Box contract follows the 0.5 threshold

*For any* heat map and candidate probabilities, if at least one probability is `>= 0.5` then `ai.box` is the tight half-open bounding box `{i0, j0, k0, i1, j1, k1}` of the `heat >= 0.5` voxels within the highest-probability candidate's cube (every such voxel satisfies `i0 <= i < i1`, `j0 <= j < j1`, `k0 <= k < k1`); if no probability is `>= 0.5` then `ai.box` is `null`.

**Validates: Requirements 2.4, 2.5**

### Property 9: Off mode is physics-only and model-free

*For any* loadable scan, calling `analyze` with `ai="off"` (or with a missing checkpoint) returns `status == "off"`, `score == 0.0`, `box == null`, an output mask equal to the physics mask, and never loads the Model.

**Validates: Requirements 3.4, 3.5, 5.4**

### Property 10: Findings match the API contract and the mask copies Volume geometry

*For any* loadable scan and *any* AI mode, `analyze` returns `(findings, mask_path)` where `findings` has exactly the `physics` (`slice_scores`, `suspicious_slices`) and `ai` (`status`, `score`, `box`) structure of `api.md`, and the written `mask.nrrd` is a uint8 image whose size, spacing, origin, and direction equal the Volume's, with values only in `{0, 1}` equal to `physics_mask OR (heat >= 0.5)`.

**Validates: Requirements 3.1, 3.3, 3.6, 5.2, 5.3**
