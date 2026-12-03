"""Noise-feature tamper classifier (built with Claude Code; see ml/research/ and ml/MODEL_CARD.md).

Scores candidate regions of a CT volume with a random forest on 32 scanner-noise and texture
features per 80^3 HU cube (noise-residual autocorrelation, residual energy, slice continuity,
kurtosis, high-frequency energy, local HU statistics).

Held-out test patients (CT-GAN, split by patient): AUC 0.874 tampered vs clean; injected vs real
tumour 1.00; removed tumour vs normal lung 0.86. Region-level result on a small test set (22
tampered regions). Research demo. Not for clinical use.

The forest is fitted at load time from ml/models/noise_clf_train.npz (train patients only,
random_state=0), so there is no pickle tied to one scikit-learn version.

Candidates: tumour-like lumps inside the lungs (multi-scale Laplacian of Gaussian) for injected
tumours, plus the physics anomaly peaks for in-painted removals.
"""
from __future__ import annotations

import os
from functools import lru_cache

import numpy as np
from scipy import ndimage, stats

CUBE = 80
PAD_HU = -1024
_TRAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "noise_clf_train.npz")


def _ac(u: np.ndarray, v: np.ndarray) -> float:
    if u.std() == 0 or v.std() == 0:
        return 0.0
    return float(np.corrcoef(u, v)[0, 1])


def extract_features(cube_hu: np.ndarray) -> np.ndarray:
    """32 features for one 80^3 HU cube centred on a candidate (same as ml/research/feats.py)."""
    c = cube_hu.astype(np.float32)
    r = np.clip((c - ndimage.median_filter(c, size=3)) / 50.0, -3, 3).astype(np.float16)
    r = r.astype(np.float32) * 50.0
    out = []
    ring = np.abs(r[12:68, 12:68, 12:68]).mean() + 1e-3
    for h in (6, 10, 16):
        sl = (slice(40 - h, 40 + h),) * 3
        rc, cc = r[sl], c[sl]
        out += [_ac(rc[:, :, 1:].ravel(), rc[:, :, :-1].ravel()),
                _ac(rc[:, 1:, :].ravel(), rc[:, :-1, :].ravel()),
                _ac(rc[1:].ravel(), rc[:-1].ravel()),
                float(np.median(np.abs(rc))), float(np.abs(rc).mean() / ring),
                float(stats.kurtosis(rc.ravel())), float(np.abs(np.diff(cc, axis=0)).mean()),
                float(cc.mean()), float(cc.std()), float((cc > -400).mean())]
    sl = (slice(24, 56),) * 3
    F = np.abs(np.fft.fftn(r[sl])) ** 2
    fr = np.sqrt(sum(np.meshgrid(*[np.fft.fftfreq(32) ** 2] * 3, indexing="ij")))
    tot = F.sum() + 1e-6
    out += [float(F[fr > 0.3].sum() / tot), float(F[(fr > 0.15) & (fr <= 0.3)].sum() / tot)]
    return np.nan_to_num(np.asarray(out, dtype=np.float32))


def cut_cube(vol: np.ndarray, k: int, j: int, i: int, size: int = CUBE) -> np.ndarray:
    """(size)^3 cube of vol (K, J, I) centred on (k, j, i), padded with air."""
    h = size // 2
    out = np.full((size,) * 3, PAD_HU, dtype=vol.dtype)
    lo = np.array([k - h, j - h, i - h])
    src_lo, src_hi = np.maximum(lo, 0), np.minimum(lo + size, vol.shape)
    if np.any(src_hi <= src_lo):
        return out
    d_lo = src_lo - lo
    d_hi = d_lo + (src_hi - src_lo)
    out[d_lo[0]:d_hi[0], d_lo[1]:d_hi[1], d_lo[2]:d_hi[2]] = \
        vol[src_lo[0]:src_hi[0], src_lo[1]:src_hi[1], src_lo[2]:src_hi[2]]
    return out


@lru_cache(maxsize=1)
def load_classifier():
    from sklearn.ensemble import RandomForestClassifier  # lazy: only when the AI track runs
    d = np.load(_TRAIN)
    return RandomForestClassifier(n_estimators=500, min_samples_leaf=3, class_weight="balanced",
                                  random_state=0, n_jobs=1).fit(d["X"], d["y"])


def lump_candidates(vol: np.ndarray, spacing, lungs_vox: np.ndarray, n_max: int = 40):
    """Tumour-like bright lumps inside the lungs, as (k, j, i) voxel indices, strongest first."""
    w = np.clip(vol[:, ::2, ::2].astype(np.float32), -1000, 400)
    lw = lungs_vox[:, ::2, ::2]
    yy, xx = np.mgrid[-8:9, -8:9]
    disk = (yy ** 2 + xx ** 2) <= 64  # ~11 mm: pulls wall-attached nodules into the lung mask
    lw = np.stack([ndimage.binary_fill_holes(ndimage.binary_closing(s, structure=disk)) for s in lw])
    lw = ndimage.binary_dilation(lw, iterations=2)
    sz, sy = float(spacing[2]), float(spacing[0]) * 2
    best = np.zeros_like(w)
    for s_mm in (2.5, 4.0, 6.0):
        best = np.maximum(best, -ndimage.gaussian_laplace(w, sigma=(s_mm / sz, s_mm / sy, s_mm / sy)) * s_mm ** 2)
    peaks = (best == ndimage.maximum_filter(best, size=5)) & lw & (w > -500) & (best > 0)
    kk, jj, ii = np.nonzero(peaks)
    order = np.argsort(-best[kk, jj, ii])[:n_max]
    return [(int(kk[o]), int(jj[o]) * 2, int(ii[o]) * 2) for o in order]


def score_points(vol: np.ndarray, points) -> np.ndarray:
    """Tamper probability for each (k, j, i) point."""
    if not points:
        return np.zeros(0, dtype=np.float32)
    clf = load_classifier()
    X = np.stack([extract_features(cut_cube(vol, *p)) for p in points])
    return clf.predict_proba(X)[:, 1].astype(np.float32)
