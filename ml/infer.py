"""AI inference helpers for the PhantomScan forensics pipeline.

This module holds the pure candidate-generation and cube-extraction logic used
by ``ml.analyze``.  Only ``numpy`` and ``scipy.ndimage`` are imported at module
top level; the deep-learning stack (``torch``/``monai``) is imported lazily
inside the scoring/Grad-CAM helpers added in later tasks, so that merely
``import ml.infer`` never pulls in the model runtime.

Index convention: arrays are ``(K, J, I)`` and voxel centres are ``(i, j, k)``
tuples, so array indexing is ``arr[k, j, i]`` (see design.md).
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage
import SimpleITK as sitk

# --- Module constants (source of truth: design.md / ml.train.CROP) -----------
CROP = 64            # cube edge length (voxels)
PAD_HU = -1024.0     # out-of-volume fill value (Hounsfield air)
MIN_SEP = 24         # minimum voxel separation between retained candidates
MAX_CANDIDATES = 32  # candidate cap
HEAT_THRESH = 0.5    # heat-map / box threshold


def _arr(image: "sitk.Image") -> np.ndarray:
    """Return the ``(K, J, I)`` numpy array backing a SimpleITK image."""
    return sitk.GetArrayFromImage(image)


def _dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    """Euclidean distance between two ``(i, j, k)`` voxel centres."""
    return float(
        np.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)
    )


def _dedup_and_cap(
    scored: list[tuple[float, tuple[int, int, int]]]
) -> list[tuple[int, int, int]]:
    """Greedily select well-separated candidates, strongest first.

    Sort by score descending, then accept a centre only if it is at least
    ``MIN_SEP`` voxels (Euclidean, over ``(i, j, k)``) from every already
    accepted centre, stopping once ``MAX_CANDIDATES`` are kept (Req 1.3, 1.4).
    """
    scored.sort(key=lambda t: t[0], reverse=True)
    kept: list[tuple[int, int, int]] = []
    for _, c in scored:
        if all(_dist(c, k) >= MIN_SEP for k in kept):
            kept.append(c)
            if len(kept) >= MAX_CANDIDATES:
                break
    return kept


def candidate_centres(physics: dict) -> list[tuple[int, int, int]]:
    """Build the list of ``(i, j, k)`` voxel centres to score (Req 1.2-1.4).

    Two candidate sources are combined, each attaching a score used only for the
    greedy dedup/cap:

    1. Connected-component centroids of the physics ``mask`` (via
       ``scipy.ndimage.label`` + ``center_of_mass``); score is the mean anomaly
       over the component, read at the rounded centroid.
    2. The top in-lung anomaly peaks of ``anomaly`` restricted to ``lungs``
       (non-lung voxels set to 0); score is the anomaly value at the peak.

    The merged candidates are deduplicated and capped by ``_dedup_and_cap``.
    """
    mask = _arr(physics["mask"]).astype(bool)      # (K, J, I)
    anom = _arr(physics["anomaly"]).astype(float)  # (K, J, I)
    lungs = _arr(physics["lungs"]).astype(bool)    # (K, J, I)

    scored: list[tuple[float, tuple[int, int, int]]] = []

    # (1) connected-component centroids of the physics mask
    lab, n = ndimage.label(mask)
    if n:
        coms = ndimage.center_of_mass(mask, lab, index=range(1, n + 1))
        for (k, j, i) in coms:
            c = (int(round(i)), int(round(j)), int(round(k)))
            scored.append((float(anom[c[2], c[1], c[0]]), c))

    # (2) top in-lung anomaly peaks
    anom_in = np.where(lungs, anom, 0.0)
    flat = np.argsort(anom_in, axis=None)[::-1]        # descending
    for idx in flat[: 8 * MAX_CANDIDATES]:             # bounded scan
        k, j, i = np.unravel_index(idx, anom_in.shape)
        if anom_in[k, j, i] <= 0:
            break
        scored.append((float(anom_in[k, j, i]), (int(i), int(j), int(k))))

    return _dedup_and_cap(scored)


def _cube_overlap(
    centre: tuple[int, int, int], shape: tuple[int, ...]
) -> tuple[tuple[slice, ...], tuple[slice, ...]] | None:
    """Overlap of the ``CROP^3`` cube at ``centre`` with a ``(K, J, I)`` volume.

    Returns ``(vol_slices, cube_slices)`` -- the in-volume region of ``shape``
    and the matching region inside the ``CROP^3`` cube -- so callers can copy or
    max-merge over exactly the voxels the cube and the volume share. Returns
    ``None`` when the cube lies entirely outside the volume. The arithmetic is
    the single source of truth shared by ``extract_cube`` and ``grad_cam_heat``,
    so cube placement and CAM placement clip at the volume edges identically.
    """
    i, j, k = centre
    half = CROP // 2
    lo = [k - half, j - half, i - half]                # (k, j, i) array order

    vol_slices: list[slice] = []
    cube_slices: list[slice] = []
    for start, size in zip(lo, shape):
        # Overlap of [start, start + CROP) with [0, size).
        src_start = max(start, 0)
        src_stop = min(start + CROP, size)
        if src_start >= src_stop:
            return None                                # no overlap on this axis
        dst_start = src_start - start                  # == max(0, -start)
        dst_stop = dst_start + (src_stop - src_start)
        vol_slices.append(slice(src_start, src_stop))
        cube_slices.append(slice(dst_start, dst_stop))

    return tuple(vol_slices), tuple(cube_slices)


def extract_cube(vol_hu: np.ndarray, centre: tuple[int, int, int]) -> np.ndarray:
    """Extract the fixed ``CROP^3`` cube centred on ``centre`` (Req 1.5).

    The cube spans ``[c - CROP//2, c + CROP//2)`` per axis in ``(k, j, i)``
    array order.  Positions that fall outside ``vol_hu`` are filled with
    ``PAD_HU`` rather than clipped, so the returned array is always exactly
    ``(CROP, CROP, CROP)`` float32.
    """
    cube = np.full((CROP, CROP, CROP), PAD_HU, dtype=np.float32)
    overlap = _cube_overlap(centre, vol_hu.shape)
    if overlap is None:
        # No overlap: the whole cube stays padded.
        return cube
    vol_slices, cube_slices = overlap
    cube[cube_slices] = vol_hu[vol_slices]
    return cube


# --- Candidate scoring (lazy torch/monai imports live inside functions) ------
# Default checkpoint location (mirrors ml.analyze.CKPT_PATH). Kept here so the
# scoring helpers can self-load a checkpoint when the caller passes ``ckpt=None``.
CKPT_PATH = "ml/models/best.pt"


def _load_checkpoint(path: str = CKPT_PATH) -> dict:
    """Load the trained checkpoint dict onto CPU (Req 0.4).

    ``torch`` is imported here, not at module top level, so that merely
    ``import ml.infer`` never pulls in the deep-learning stack. The checkpoint
    is the ``{"arch", "state_dict", "crop", "hu_window"}`` dict saved by
    ``ml.train``.
    """
    import torch

    return torch.load(path, map_location="cpu")


def _build_scored_model(ckpt: dict):
    """Build the classifier from a checkpoint and put it in eval mode.

    Uses ``ml.train.build_model(ckpt["arch"])`` so inference matches the trained
    architecture, loads ``ckpt["state_dict"]``, and returns the model in
    ``eval()`` mode ready for a ``torch.no_grad()`` forward pass. ``torch`` is
    not needed directly here; ``ml.train`` is imported lazily so the import cost
    stays inside the scoring path.
    """
    from ml.train import build_model

    model = build_model(ckpt["arch"])
    model.load_state_dict(ckpt["state_dict"])
    model.eval()
    return model


def score_candidates(
    vol_hu: np.ndarray,
    centres: list[tuple[int, int, int]],
    ckpt: dict | None = None,
) -> list[float]:
    """Return one tamper probability per centre, in input order (Req 1.1, 1.6).

    The empty centre list yields the empty score list. Otherwise each candidate
    is extracted as a ``CROP^3`` cube, HU-normalised with the exact training
    window via ``ml.train.normalise``, stacked into a single
    ``(N, 1, CROP, CROP, CROP)`` float32 tensor, and run through one batched CPU
    forward pass under ``torch.no_grad()``. The probability is softmax channel 1
    (the tampered class).

    ``torch`` and ``ml.train`` are imported inside this function so that merely
    ``import ml.infer`` never loads the deep-learning stack. A single batched
    pass with the 32-candidate cap keeps this within the 90s CPU / 300-slice
    budget (Req 6.1).
    """
    if not centres:
        return []

    import torch
    from ml.train import normalise

    ckpt = ckpt if ckpt is not None else _load_checkpoint(CKPT_PATH)
    model = _build_scored_model(ckpt)

    cubes = [normalise(extract_cube(vol_hu, c)) for c in centres]
    x = torch.from_numpy(np.stack(cubes)[:, None]).float()  # (N, 1, 64, 64, 64)
    with torch.no_grad():
        logits = model(x)                                   # batched CPU forward
        probs = torch.softmax(logits, dim=1)[:, 1]          # channel 1 = tampered
    return [float(p) for p in probs]


# --- Grad-CAM heat map and bounding box --------------------------------------
def _norm01(m: np.ndarray) -> np.ndarray:
    """Rescale an array to ``[0, 1]`` (constant arrays map to all zeros).

    A per-cube min-max rescale keeps every CAM comparable before placement, so
    the merged heat map stays within ``[0, 1]`` (design Property 6).
    """
    m = np.asarray(m, dtype=np.float32)
    lo = float(m.min())
    hi = float(m.max())
    if hi <= lo:
        return np.zeros_like(m)
    return ((m - lo) / (hi - lo)).astype(np.float32)


def _resize_to_cube(m: np.ndarray, size: int = CROP) -> np.ndarray:
    """Resize a Grad-CAM map to a ``size^3`` cube with trilinear interpolation.

    MONAI's ``GradCAM`` returns a ``(1, 1, d, d, d)`` map whose spatial extent
    matches the ``layer4`` feature grid, so it must be upsampled to the ``CROP``
    cube before placement. ``torch`` is imported lazily by the caller; the map
    arrives here as a numpy array squeezed to its spatial dims.
    """
    import torch
    import torch.nn.functional as F

    t = torch.as_tensor(np.asarray(m, dtype=np.float32))
    while t.dim() < 5:
        t = t.unsqueeze(0)                             # -> (1, 1, d, d, d)
    t = F.interpolate(t, size=(size, size, size), mode="trilinear", align_corners=False)
    return t.squeeze(0).squeeze(0).cpu().numpy().astype(np.float32)


def _max_merge_into(
    heat: np.ndarray, cube: np.ndarray, centre: tuple[int, int, int]
) -> None:
    """Max-merge a ``CROP^3`` ``cube`` into ``heat`` at ``centre`` in place.

    Only the in-volume overlap is written, using the same edge clipping as
    ``extract_cube`` (via ``_cube_overlap``), and the merge is an element-wise
    maximum so the result is order-independent (design Property 6).
    """
    overlap = _cube_overlap(centre, heat.shape)
    if overlap is None:
        return
    vol_slices, cube_slices = overlap
    np.maximum(heat[vol_slices], cube[cube_slices], out=heat[vol_slices])


def grad_cam_heat(
    vol_hu: np.ndarray,
    centres: list[tuple[int, int, int]],
    probs: list[float],
    ckpt: dict | None = None,
) -> np.ndarray:
    """Build the full ``(K, J, I)`` Grad-CAM heat map (Req 2.1, 2.2).

    Starting from an all-zero map, a Grad-CAM is computed only for candidates
    whose probability is ``>= HEAT_THRESH`` (0.5). Each CAM is resized to
    ``CROP^3``, rescaled to ``[0, 1]``, and max-merged into the full map over
    the candidate's in-volume cube overlap. Max-merge is order-independent and
    keeps every heat value within ``[0, 1]``. When no candidate is confirmed the
    all-zero map is returned, so ``torch``/``monai`` are only touched when at
    least one candidate reaches the threshold.

    ``torch`` and ``monai.visualize`` are imported inside this function so that
    merely ``import ml.infer`` never loads the deep-learning stack. Running
    Grad-CAM only on the confirmed subset keeps the backward passes bounded and
    within the 90s CPU / 300-slice budget (Req 6.1).
    """
    heat = np.zeros(vol_hu.shape, dtype=np.float32)    # (K, J, I)
    confirmed = [c for c, p in zip(centres, probs) if p >= HEAT_THRESH]
    if not confirmed:
        return heat

    import torch
    from monai.visualize import GradCAM
    from ml.train import normalise

    ckpt = ckpt if ckpt is not None else _load_checkpoint(CKPT_PATH)
    model = _build_scored_model(ckpt)
    cam = GradCAM(nn_module=model, target_layers="layer4")

    for centre in confirmed:
        cube = normalise(extract_cube(vol_hu, centre))
        x = torch.from_numpy(cube[None, None]).float()  # (1, 1, 64, 64, 64)
        m = cam(x)                                       # (1, 1, d, d, d)
        m = _resize_to_cube(np.asarray(m), CROP)         # -> (64, 64, 64) float
        m = _norm01(m)                                   # rescale to [0, 1]
        _max_merge_into(heat, m, centre)                 # element-wise max placement
    return heat


def heat_box(
    heat: np.ndarray, top_centre: tuple[int, int, int]
) -> dict | None:
    """Tight half-open bounding box of ``heat >= HEAT_THRESH`` (Req 2.4, 2.5).

    Attention is restricted to the top candidate's ``CROP^3`` cube region of the
    full heat map. The returned box ``{i0, j0, k0, i1, j1, k1}`` uses inclusive
    minimum indices ``(i0, j0, k0)`` and exclusive maximum indices
    ``(i1, j1, k1)`` (half-open, like Python slices), so the suspicious region
    is ``heat[k0:k1, j0:j1, i0:i1] >= HEAT_THRESH``. Returns ``None`` when no
    voxel in the region reaches the threshold.
    """
    overlap = _cube_overlap(top_centre, heat.shape)
    if overlap is None:
        return None
    vol_slices, _ = overlap
    ks, js, is_ = vol_slices                           # (k, j, i) array order

    region = heat[vol_slices]
    hits = region >= HEAT_THRESH
    if not hits.any():
        return None

    # Per-axis min/max of the hit voxels, offset back to full-volume indices.
    kk, jj, ii = np.where(hits)
    k0 = int(ks.start + kk.min())
    k1 = int(ks.start + kk.max() + 1)                  # exclusive
    j0 = int(js.start + jj.min())
    j1 = int(js.start + jj.max() + 1)
    i0 = int(is_.start + ii.min())
    i1 = int(is_.start + ii.max() + 1)
    return {"i0": i0, "j0": j0, "k0": k0, "i1": i1, "j1": j1, "k1": k1}
