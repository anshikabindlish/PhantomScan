"""CPU-only, physics-based CT tamper detector.

`run_physics` loads a DICOM series, finds the lungs, measures residual-noise
features in local 3D windows, converts them to a per-voxel suspicion score, and
returns per-slice scores plus geometry-aligned SimpleITK images. It never trains
or loads a neural network.

Grids (see .kiro/specs/forensics-physics/design.md):
  - Voxel grid  (K, J, I)     : the full volume from ``load_series``; returned images live here.
  - Working grid (K, J/2, I/2): voxel grid downsampled 2x in-plane; residual/features run here.
  - Window grid (Wk, Wj, Wi)  : one cell per 16^3 window on a stride-8 lattice over the working grid.

Dependencies beyond the Python 3.10 standard library: numpy, scipy, SimpleITK.
"""
from __future__ import annotations

import numpy as np
import SimpleITK as sitk
from scipy import ndimage

from ml.data.load import load_series
from ml.data import make_patches

# --- constants -------------------------------------------------------------

EPS = 1e-6
WINDOW = 16          # 16x16x16 feature window (working-grid voxels)
STRIDE = 8           # stride-8 lattice for window placement
MIN_COMPONENT = 50   # drop mask components smaller than this many voxels
W_AC, W_SD, W_MJ = 0.5, 0.3, 0.2  # feature weights (sum to 1.0)


# --- geometry / resampling helpers -----------------------------------------

def _to_image(arr: np.ndarray, ref_image: sitk.Image, dtype) -> sitk.Image:
    """Wrap a (k, j, i) array as a SimpleITK image sharing ref_image's geometry.

    ``CopyInformation`` carries size, spacing, origin and direction from the
    source volume so every returned image matches the Volume (Req 1.8).
    """
    img = sitk.GetImageFromArray(np.ascontiguousarray(arr))
    img = sitk.Cast(img, dtype)
    img.CopyInformation(ref_image)
    return img


def _upsample(small: np.ndarray, out_shape, order: int) -> np.ndarray:
    """Resize ``small`` to exactly ``out_shape`` with ``scipy.ndimage.zoom``.

    ``zoom`` output can be off by a voxel from rounding, so the result is
    cropped and/or padded (edge-replicated) to the exact target shape. ``order``
    selects interpolation: 0 = nearest (crisp binary masks), 1 = linear.
    """
    out_shape = tuple(int(s) for s in out_shape)
    small = np.asarray(small)
    in_shape = small.shape
    if in_shape == out_shape:
        return small.copy()
    factors = tuple(o / max(i, 1) for o, i in zip(out_shape, in_shape))
    zoomed = ndimage.zoom(small.astype(np.float32), factors, order=order)

    # Force the exact target shape: crop any overshoot, pad any shortfall.
    out = np.zeros(out_shape, dtype=zoomed.dtype)
    crop = tuple(slice(0, min(z, o)) for z, o in zip(zoomed.shape, out_shape))
    out[crop] = zoomed[crop]
    # Edge-replicate into any remaining padded region so boundaries stay filled.
    for axis, (z, o) in enumerate(zip(zoomed.shape, out_shape)):
        if z < o:
            idx = [slice(None)] * len(out_shape)
            idx[axis] = slice(z - 1, z)
            edge = out[tuple(idx)]
            pad_idx = [slice(None)] * len(out_shape)
            pad_idx[axis] = slice(z, o)
            out[tuple(pad_idx)] = edge
    if small.dtype == bool:
        return out > 0
    return out.astype(small.dtype)


# --- lung mask -------------------------------------------------------------

def _lung_mask_full(vol: np.ndarray):
    """Lung masks on the working grid and the voxel grid.

    Reuses ``make_patches.lung_mask`` unchanged (air-inside-body, drop
    border-connected components, keep two largest, erode). Running it at
    ``step=2`` produces the mask on exactly the working grid
    (``vol[:, ::2, ::2]``); that working-grid mask is then nearest-neighbour
    upsampled to the full voxel grid for the returned ``lungs`` image (Req 2.10).

    Returns ``(lungs_vox, lungs_work)``.
    """
    lungs_work = make_patches.lung_mask(vol, step=2)        # (K, J//2, I//2) bool
    lungs_vox = _upsample(lungs_work, vol.shape, order=0) > 0  # NN -> (K, J, I)
    return lungs_vox, lungs_work


# --- residual features -----------------------------------------------------

def _window_features(resid: np.ndarray):
    """Three residual-noise features per 16^3 window on a stride-8 lattice.

    Windows of size ``WINDOW`` (16) are placed on a ``STRIDE`` (8) lattice over
    the working-grid residual: window ``(a, b, c)`` covers working voxels
    ``[8a:8a+16, 8b:8b+16, 8c:8c+16]``. The window count along an axis of
    length ``L`` is ``max(1, (L - 16)//8 + 1)`` so at least one window exists on
    axes shorter than a full window (Req 2.2).

    All three features are computed vectorized over a strided sliding-window
    view rather than a Python loop over windows:

    - Autocorrelation_Feature: lag-1 in-plane (``i``-direction) autocorrelation
      of the residual, mean-centred per window and normalized by variance with
      ``EPS``; lies in roughly ``[-1, 1]``. Lower => suspicious.
    - SliceDiff_Feature: mean ``|diff along k|`` within the window. Lower =>
      suspicious.
    - MaxJump_Feature: max of that same slice-to-slice ``|diff|``. Higher =>
      suspicious.

    Returns ``(f_ac, f_sd, f_mj)``, each a ``(Wk, Wj, Wi)`` float32 map on the
    window grid. If any window would not fit (an axis shorter than ``WINDOW``),
    the residual is edge-padded up to ``WINDOW`` so exactly one window remains
    on that axis, matching the ``max(1, ...)`` count.
    """
    r = np.asarray(resid, dtype=np.float32)

    # Guarantee every axis is at least WINDOW long so sliding_window_view yields
    # at least one window; the max(1, ...) count below then sees a valid axis.
    pad = [(0, max(0, WINDOW - s)) for s in r.shape]
    if any(hi for _, hi in pad):
        r = np.pad(r, pad, mode="edge")

    Wk, Wj, Wi = (max(1, (L - WINDOW) // STRIDE + 1) for L in r.shape)

    # (nk, nj, ni, 16, 16, 16) view of every unit-stride window, then subsample
    # the leading lattice axes at STRIDE to land on the stride-8 grid. The view
    # is read-only and shares memory; reductions below materialize results.
    view = np.lib.stride_tricks.sliding_window_view(r, (WINDOW, WINDOW, WINDOW))
    view = view[::STRIDE, ::STRIDE, ::STRIDE][:Wk, :Wj, :Wi]  # (Wk, Wj, Wi, 16, 16, 16)

    # --- (b)/(c) slice-to-slice difference along k (window axis 3) ---------
    d = np.abs(np.diff(view, axis=3))              # (Wk, Wj, Wi, 15, 16, 16)
    red = (3, 4, 5)                                # the per-window voxel axes
    f_sd = d.mean(axis=red).astype(np.float32)     # SliceDiff: mean |dk|
    f_mj = d.max(axis=red).astype(np.float32)      # MaxJump: max |dk|

    # --- (a) lag-1 in-plane (i-direction) autocorrelation ------------------
    # Mean-centre each window, then correlate it with its one-voxel i-shift,
    # normalized by the geometric mean of the two sub-window variances (EPS
    # guards flat windows -> ac = 0 rather than NaN).
    mean = view.mean(axis=red, keepdims=True)
    centred = view - mean                           # (Wk, Wj, Wi, 16, 16, 16)
    a = centred[..., :, :, :-1]                     # i and i+1 overlap region
    b = centred[..., :, :, 1:]
    num = (a * b).sum(axis=red)
    den = np.sqrt((a * a).sum(axis=red) * (b * b).sum(axis=red)) + EPS
    f_ac = (num / den).astype(np.float32)           # Autocorrelation in ~[-1, 1]

    return f_ac, f_sd, f_mj


# --- scoring ---------------------------------------------------------------

def _window_grid_shape(work_shape) -> tuple[int, int, int]:
    """Window-grid shape (Wk, Wj, Wi) for a working grid of shape ``work_shape``.

    Matches the lattice ``_window_features`` places: along an axis of length
    ``L`` there are ``max(1, (L - 16)//8 + 1)`` windows, with any axis shorter
    than ``WINDOW`` edge-padded up to ``WINDOW`` so exactly one window remains.
    """
    return tuple(max(1, (max(L, WINDOW) - WINDOW) // STRIDE + 1) for L in work_shape)


def _lung_windows(lungs_work: np.ndarray) -> np.ndarray:
    """Per-window lung membership on the window grid (Req 2.3).

    Window ``(a, b, c)`` is a lung window iff its centre ``(8a+8, 8b+8, 8c+8)``
    lies inside ``lungs_work``. Centres that fall past the (possibly edge-padded)
    working grid are clamped to the last valid index, consistent with the
    edge-padding ``_window_features`` applies on short axes.

    Returns a ``(Wk, Wj, Wi)`` boolean map.
    """
    Wk, Wj, Wi = _window_grid_shape(lungs_work.shape)
    K, J, I = lungs_work.shape

    ck = np.clip(STRIDE * np.arange(Wk) + STRIDE, 0, K - 1)
    cj = np.clip(STRIDE * np.arange(Wj) + STRIDE, 0, J - 1)
    ci = np.clip(STRIDE * np.arange(Wi) + STRIDE, 0, I - 1)

    return lungs_work[np.ix_(ck, cj, ci)]


def _robust_z(feat: np.ndarray, lung_win: np.ndarray) -> np.ndarray:
    """Robust z-score of ``feat`` using the lung-window median and MAD (Req 2.3).

    The baseline (median and MAD) is taken over only the windows whose centre
    lies inside the lungs, so it reflects lung noise rather than air or body
    wall. ``z = (feat - med) / (1.4826*MAD + eps)`` with ``eps = EPS``. If the
    MAD is 0 (degenerate, e.g. a flat phantom) the scale is ``EPS``, so every
    ``z`` collapses toward 0 and that feature neutralizes instead of exploding.

    Falls back to all windows if no window centre lands inside the lungs, so the
    statistics are always defined.
    """
    feat = np.asarray(feat, dtype=np.float32)
    sel = feat[lung_win] if lung_win.any() else feat.ravel()
    med = np.median(sel)
    mad = np.median(np.abs(sel - med))
    return ((feat - med) / (1.4826 * mad + EPS)).astype(np.float32)


def _combine_anomaly(f_ac, f_sd, f_mj, lung_win) -> np.ndarray:
    """Window-grid anomaly in 0..1 from the three residual features (Req 2.3, 2.4).

    Each feature is converted to a robust z-score over the lung windows, then
    signed so a suspicious value is positive: autocorrelation and slice-diff are
    suspicious when *low* (``-z``), the max slice jump is suspicious when *high*
    (``+z``). The signed z-scores are combined as a fixed weighted mean and
    mapped to 0..1 with a logistic:

        s        = 0.5*z_ac + 0.3*z_sd + 0.2*z_mj
        anom_win = 1 / (1 + exp(-s))

    Returns a ``(Wk, Wj, Wi)`` float32 map with every value in ``[0, 1]``.
    """
    z_ac = -_robust_z(f_ac, lung_win)      # low autocorrelation => suspicious
    z_sd = -_robust_z(f_sd, lung_win)      # low slice-diff      => suspicious
    z_mj = +_robust_z(f_mj, lung_win)      # high max jump       => suspicious

    s = W_AC * z_ac + W_SD * z_sd + W_MJ * z_mj
    anom_win = 1.0 / (1.0 + np.exp(-s))
    return np.nan_to_num(anom_win, nan=0.0, posinf=1.0, neginf=0.0).astype(np.float32)


# --- public API ------------------------------------------------------------

def run_physics(scan_dir: str, threshold: float = 0.8) -> dict:
    """Score how likely each axial slice of a CT series has been tampered with.

    Loads the series at ``scan_dir``, locates the lungs, and (in later stages)
    measures residual-noise features to produce a per-voxel suspicion score.
    Returns a dict with keys ``slice_scores``, ``suspicious_slices``,
    ``anomaly``, ``mask`` and ``lungs`` (Req 1.2). Any loadable scan returns a
    complete valid dict without raising (Req 4.1); load failures from
    ``load_series`` propagate by design (an unloadable scan is out of contract).
    """
    image = load_series(scan_dir)              # sitk int16 HU, (k, j, i) -- geometry source of truth
    vol = sitk.GetArrayFromImage(image)        # voxel grid (K, J, I)

    try:
        return _run_physics_body(image, vol, threshold)
    except Exception:
        # A loadable scan must always yield a valid result (Req 4.1). If the
        # pipeline hits a degenerate case, fall back to a geometry-correct
        # zero result rather than raising.
        empty_lungs = np.zeros(vol.shape, dtype=bool)
        return _empty_result(image, vol, empty_lungs)


def _run_physics_body(image: sitk.Image, vol: np.ndarray, threshold: float) -> dict:
    """Pipeline body: build grids, the lung mask, and route the empty-scan path.

    Feature extraction, scoring and voxel-grid assembly are added by later
    tasks; this scaffold wires loading, the grids and the no-lung early return.
    """
    # Lung masks on the voxel grid (for masking / the lungs image) and on the
    # working grid (for selecting lung windows during normalization).
    lungs_vox, lungs_work = _lung_mask_full(vol)

    # Working grid: 2x in-plane downsample, k kept full (Req 3.4). This is the
    # grid the residual and windowed features run on in later tasks.
    work = vol[:, ::2, ::2].astype(np.float32)
    # Align the working-grid lung mask to `work` exactly: lung_mask(step=2) uses
    # the same `vol[:, ::2, ::2]` slicing, so shapes already match, but clip
    # defensively so `lungs_work` and `work` never disagree by a voxel.
    lungs_work = lungs_work[: work.shape[0], : work.shape[1], : work.shape[2]]
    _ = work  # working grid is consumed by the residual/feature tasks (2-4)

    # No-lung early return (Req 4.2-4.5): nothing to score, so emit a complete,
    # geometry-correct zero result and the lungs image as computed.
    if lungs_work.sum() == 0:
        return _empty_result(image, vol, lungs_vox)

    # Residual = working grid minus its 3x3x3 median filter (Req 2.1, 3.4).
    # The median filter is the dominant cost, which is why it runs on the
    # 2x-downsampled working grid rather than the full voxel grid.
    resid = work - ndimage.median_filter(work, size=3)

    # Three residual-noise features per 16^3 / stride-8 window (Req 2.2). These
    # window-grid maps feed the z-scoring and weighted logistic below.
    f_ac, f_sd, f_mj = _window_features(resid)

    # Per-window lung membership (window centre inside lungs_work), computed on
    # the same stride-8 lattice the features use so it indexes them 1:1.
    lung_win = _lung_windows(lungs_work)

    # Robust z-score each feature over the lung windows, sign so suspicious is
    # positive, combine with fixed weights, and map to 0..1 with a logistic
    # (Req 2.3, 2.4). anom_win lives on the window grid; task 4 upsamples it to
    # the voxel grid, zeros it outside the lungs, and assembles the result dict.
    anom_win = _combine_anomaly(f_ac, f_sd, f_mj, lung_win)

    # Upsample the window-grid anomaly back to the voxel grid in two steps
    # (Req 2.4): window grid -> working grid (order=1, smooth blend across the
    # stride-8 lattice), then working grid -> voxel grid (zoom (1, 2, 2), k kept
    # full, in-plane x2). nan_to_num is a cheap safety net for any degenerate
    # interpolation before thresholding.
    anom_work = _upsample(anom_win, work.shape, order=1)
    anom_vox = _upsample(anom_work, vol.shape, order=1)
    anom_vox = np.nan_to_num(anom_vox, nan=0.0, posinf=1.0, neginf=0.0).astype(np.float32)

    # Confine the anomaly to the lungs: 0.0 everywhere outside the lung mask
    # (Req 2.5), so slice_scores and the mask can only flag in-lung voxels.
    anom_vox[~lungs_vox] = 0.0

    # Anomaly_Image: float32 0..1 at volume geometry (Req 1.5, 1.8).
    anomaly = _to_image(anom_vox, image, sitk.sitkFloat32)

    # Per-slice score = max anomaly within the slice, ordered by k, length K
    # (Req 1.3, 2.6). Non-lung / all-zero slices give 0.0.
    slice_scores = [float(anom_vox[k].max()) for k in range(vol.shape[0])]

    # Raw mask: in-lung voxels at or above the threshold (Req 2.7). Then drop
    # every connected component smaller than MIN_COMPONENT voxels (Req 2.8).
    mask_raw = ((anom_vox >= threshold) & lungs_vox).astype(np.uint8)
    mask_clean = _drop_small_components(mask_raw)

    # Mask_Image (uint8, 1 = suspicious) and Lungs_Image (uint8, 1 = lung),
    # both at volume geometry (Req 1.6, 1.7, 1.8).
    mask = _to_image(mask_clean, image, sitk.sitkUInt8)
    lungs = _to_image(lungs_vox.astype(np.uint8), image, sitk.sitkUInt8)

    # Suspicious slices: ascending k where the cleaned mask has any voxel set
    # (Req 1.4, 2.9).
    suspicious_slices = sorted(k for k in range(vol.shape[0]) if mask_clean[k].any())

    return {
        "slice_scores": slice_scores,
        "suspicious_slices": suspicious_slices,
        "anomaly": anomaly,
        "mask": mask,
        "lungs": lungs,
    }


def _drop_small_components(mask: np.ndarray) -> np.ndarray:
    """Zero every connected component of ``mask`` smaller than ``MIN_COMPONENT`` (Req 2.8).

    Labels the 1-voxels with ``scipy.ndimage.label``, sums each label's voxel
    count with ``ndimage.sum``, and keeps only components with at least
    ``MIN_COMPONENT`` voxels. Returns a uint8 array of the same shape.
    """
    if mask.sum() == 0:
        return mask.astype(np.uint8)
    lab, n = ndimage.label(mask)
    if n == 0:
        return np.zeros_like(mask, dtype=np.uint8)
    sizes = ndimage.sum(mask, lab, index=np.arange(1, n + 1))
    keep = {i + 1 for i, sz in enumerate(sizes) if sz >= MIN_COMPONENT}
    if not keep:
        return np.zeros_like(mask, dtype=np.uint8)
    cleaned = np.isin(lab, list(keep)).astype(np.uint8)
    return cleaned


def _empty_result(image: sitk.Image, vol: np.ndarray, lungs_vox: np.ndarray) -> dict:
    """A complete, geometry-correct zero result (Req 4.2-4.5).

    ``slice_scores`` is all zeros of length K, ``suspicious_slices`` empty, and
    ``anomaly``/``mask`` are all-zero images; ``lungs`` is the mask as computed.
    """
    K = vol.shape[0]
    zeros_f = np.zeros(vol.shape, dtype=np.float32)
    zeros_u = np.zeros(vol.shape, dtype=np.uint8)
    return {
        "slice_scores": [0.0] * K,
        "suspicious_slices": [],
        "anomaly": _to_image(zeros_f, image, sitk.sitkFloat32),
        "mask": _to_image(zeros_u, image, sitk.sitkUInt8),
        "lungs": _to_image(lungs_vox.astype(np.uint8), image, sitk.sitkUInt8),
    }
