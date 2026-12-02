"""Pytest suite for ``ml/physics.py`` on synthetic DICOM (no real patient data).

Fixtures build a small synthetic lung phantom once per module, write it out as a
DICOM series, load it through the production loader, and run ``run_physics`` a
single time. The loaded volume and the result dict are then shared across the
contract, geometry, confinement, and behavioral tests so the (relatively costly)
load + physics pass runs only once.

Fixtures exposed for reuse by the sibling tests (tasks 5.2-5.7):

- ``phantom_series_dir`` : path to a written synthetic DICOM series (has lungs).
- ``phantom_image``      : the ``sitk`` volume from ``load_series`` (geometry truth).
- ``phantom_result``     : the ``run_physics`` result dict for that volume.

Manual real-data check (Req 5.5) is documented in task 5.7; it is deliberately
not run in CI.
"""
from __future__ import annotations

import numpy as np
import pytest
import SimpleITK as sitk

from ml.data.load import load_series
from ml.physics import run_physics
from ml.tests.synth_dicom import phantom, write_series

# Keep the phantom small so the whole suite runs in seconds (design: 40x96x96
# default). A fixed seed makes the series deterministic across runs.
PHANTOM_SHAPE = (40, 96, 96)
PHANTOM_SEED = 0


@pytest.fixture(scope="module")
def phantom_series_dir(tmp_path_factory) -> str:
    """Write a small synthetic lung phantom as a DICOM series; return its directory.

    Uses ``phantom`` (body ellipse with two lung carve-outs plus Gaussian noise)
    and ``write_series`` from ``ml/tests/synth_dicom.py`` (Req 5.2). The series
    is written once per module into a ``tmp_path_factory`` directory and reused
    by every test that needs a loadable scan with lungs.
    """
    hu = phantom(shape=PHANTOM_SHAPE, seed=PHANTOM_SEED)
    out_dir = tmp_path_factory.mktemp("phantom_series")
    return write_series(hu, str(out_dir))


@pytest.fixture(scope="module")
def phantom_image(phantom_series_dir):
    """The loaded ``sitk`` volume for the phantom series (geometry source of truth).

    Loaded with the production ``load_series`` so tests compare ``run_physics``
    output geometry against exactly the volume the module itself consumes.
    """
    return load_series(phantom_series_dir)


@pytest.fixture(scope="module")
def phantom_result(phantom_series_dir) -> dict:
    """The ``run_physics`` result dict for the phantom series, computed once.

    Shared across the contract / geometry / confinement / behavioral tests so
    the load + physics pass runs a single time per module (Req 5.1).
    """
    return run_physics(phantom_series_dir)


def test_run_physics_smoke(phantom_image, phantom_result):
    """Smoke: the phantom loads with lungs and the result carries the five keys.

    This exercises the fixtures end to end and pins the result contract's key
    set so the sibling tests have a known-good shared result to build on
    (Req 1.2, 5.1).
    """
    # The phantom must actually contain lungs, otherwise the shared result would
    # exercise only the empty-scan path and the behavioral tests would be moot.
    lungs = sitk.GetArrayFromImage(phantom_result["lungs"])
    assert lungs.sum() > 0, "phantom fixture produced no lungs"

    assert set(phantom_result) == {
        "slice_scores",
        "suspicious_slices",
        "anomaly",
        "mask",
        "lungs",
    }


# ---------------------------------------------------------------------------
# 5.2  Geometry test (Property 1)
# ---------------------------------------------------------------------------

def test_output_geometry_matches_volume(phantom_image, phantom_result):
    """Each returned image shares the loaded volume's geometry (Property 1).

    ``anomaly``, ``mask`` and ``lungs`` must carry identical size, spacing,
    origin and direction to the Volume ``load_series`` produced, so the
    integrity endpoint and the NRRD mask download line up with the scan
    (Req 1.8, 5.3).
    """
    for key in ("anomaly", "mask", "lungs"):
        img = phantom_result[key]
        assert img.GetSize() == phantom_image.GetSize(), key
        assert img.GetSpacing() == phantom_image.GetSpacing(), key
        assert img.GetOrigin() == phantom_image.GetOrigin(), key
        assert img.GetDirection() == phantom_image.GetDirection(), key


# ---------------------------------------------------------------------------
# 5.3  Contract, ranges, and mask tests (Properties 2, 3, 4, 6)
# ---------------------------------------------------------------------------

def test_result_contract_keys(phantom_result):
    """The result dict carries exactly the five contract keys (Property 7, Req 1.2)."""
    assert set(phantom_result) == {
        "slice_scores",
        "suspicious_slices",
        "anomaly",
        "mask",
        "lungs",
    }


def test_slice_scores_length_and_range(phantom_image, phantom_result):
    """``slice_scores`` has one float in 0..1 per slice, ordered by k (Property 2).

    Length equals the number of slices in the Volume and every value lies in
    the closed range 0.0..1.0 (Req 1.3).
    """
    K = phantom_image.GetSize()[2]  # sitk size is (I, J, K)
    scores = phantom_result["slice_scores"]
    assert len(scores) == K
    for s in scores:
        assert isinstance(s, float)
        assert 0.0 <= s <= 1.0


def test_anomaly_range_and_dtype(phantom_result):
    """``anomaly`` is float32 with every voxel in 0..1 (Property 2, Req 1.5)."""
    assert phantom_result["anomaly"].GetPixelID() == sitk.sitkFloat32
    anom = sitk.GetArrayFromImage(phantom_result["anomaly"])
    assert anom.dtype == np.float32
    assert anom.min() >= 0.0
    assert anom.max() <= 1.0


def test_mask_and_lungs_dtype_and_values(phantom_result):
    """``mask`` and ``lungs`` are uint8 images whose values are each 0 or 1 (Property 2).

    Req 1.6 (mask 1=suspicious/0=other) and Req 1.7 (lungs 1=lung).
    """
    for key in ("mask", "lungs"):
        img = phantom_result[key]
        assert img.GetPixelID() == sitk.sitkUInt8, key
        arr = sitk.GetArrayFromImage(img)
        assert arr.dtype == np.uint8, key
        assert set(np.unique(arr)).issubset({0, 1}), key


def test_suspicious_slices_sorted_unique_in_range(phantom_image, phantom_result):
    """``suspicious_slices`` is strictly ascending 0-based indices in [0, K) (Property 3, Req 1.4)."""
    K = phantom_image.GetSize()[2]
    sus = phantom_result["suspicious_slices"]
    assert all(isinstance(k, int) for k in sus)
    # Strictly ascending => sorted and unique.
    assert sus == sorted(sus)
    assert len(set(sus)) == len(sus)
    for k in sus:
        assert 0 <= k < K


def test_suspicious_slices_agree_with_mask(phantom_result):
    """A slice is suspicious iff its mask slice holds a 1 voxel (Property 4, Req 2.9)."""
    mask = sitk.GetArrayFromImage(phantom_result["mask"])
    K = mask.shape[0]
    expected = [k for k in range(K) if mask[k].any()]
    assert phantom_result["suspicious_slices"] == expected


def test_mask_has_no_small_components(phantom_result):
    """Every connected mask component has at least 50 voxels (Property 6, Req 2.8)."""
    from scipy import ndimage

    mask = sitk.GetArrayFromImage(phantom_result["mask"])
    if mask.sum() == 0:
        return  # no components to check
    lab, n = ndimage.label(mask)
    sizes = ndimage.sum(mask, lab, index=np.arange(1, n + 1))
    assert sizes.min() >= 50


def test_mask_has_at_most_three_components(phantom_result):
    """The mask keeps at most the 3 strongest connected components (Req 6.4).

    On real scans the relative cutoff flagged 100-170 slices; keeping only the
    3 components with the highest peak anomaly narrows the mask. This asserts
    the resulting mask never holds more than 3 connected components.
    """
    from scipy import ndimage

    mask = sitk.GetArrayFromImage(phantom_result["mask"])
    _, n = ndimage.label(mask)
    assert n <= 3


# ---------------------------------------------------------------------------
# 5.4  Empty / no-lung test (Property 8)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def lung_free_series_dir(tmp_path_factory) -> str:
    """A loadable series with no detectable lungs: a uniform soft-tissue block.

    A constant ~40 HU volume has no air-inside-body region, so the reused lung
    detection logic finds nothing. This exercises the empty-scan path (Req 4)
    while still being a Loadable_Scan that ``load_series`` reads without raising.
    """
    hu = np.full((24, 64, 64), 40, dtype=np.int16)
    out_dir = tmp_path_factory.mktemp("lung_free_series")
    return write_series(hu, str(out_dir))


def test_no_lung_scan_returns_zeroed_result(lung_free_series_dir):
    """A lung-free scan yields a zeroed, geometry-correct result (Property 8).

    ``slice_scores`` all 0.0, ``suspicious_slices`` empty, ``anomaly`` and
    ``mask`` all-zero, and the three images still match the Volume geometry
    (Req 4.2, 4.3, 4.4, 5.4).
    """
    image = load_series(lung_free_series_dir)
    result = run_physics(lung_free_series_dir)

    K = image.GetSize()[2]
    assert result["slice_scores"] == [0.0] * K
    assert result["suspicious_slices"] == []

    anom = sitk.GetArrayFromImage(result["anomaly"])
    mask = sitk.GetArrayFromImage(result["mask"])
    assert anom.dtype == np.float32 and not anom.any()
    assert mask.dtype == np.uint8 and not mask.any()

    # Geometry still matches the Volume on the empty-scan path (Req 4.4).
    for key in ("anomaly", "mask", "lungs"):
        img = result[key]
        assert img.GetSize() == image.GetSize(), key
        assert img.GetSpacing() == image.GetSpacing(), key
        assert img.GetOrigin() == image.GetOrigin(), key
        assert img.GetDirection() == image.GetDirection(), key


# ---------------------------------------------------------------------------
# 5.5  Injected-patch detection test (behavioral)
# ---------------------------------------------------------------------------

# A larger phantom gives each 16^3 working window (= 32 voxels in-plane, 16 in k)
# room to sit entirely inside the injected region, so the anomaly signal there is
# not diluted by surrounding real noise. Still tens of slices => runs in seconds.
PATCH_PHANTOM_SHAPE = (48, 128, 128)
PATCH_SEED = 7

# Patch / clean half-extents on the voxel grid. 2*18 = 36 in-plane > one 32-voxel
# window footprint; 2*8 = 16 in k == one full window in k.
_PATCH_HK, _PATCH_HJ, _PATCH_HI = 8, 18, 18


def _lung_core_centres(hu: np.ndarray):
    """Deep-interior lung centres per side (left/right) on the voxel grid.

    Erodes the physics lung mask a few more voxels so the returned centres sit
    well clear of the lung boundary (and of the lung-mask erosion), then returns
    ``((li, lj), (ri, rj), kc)``: the in-plane centre of each lung and a shared
    central slice ``kc``. Both regions are deep in-lung so they share the same
    noise baseline, making the patch-vs-clean comparison fair.
    """
    from scipy import ndimage as _ndi

    from ml.physics import _lung_mask_full

    lungs_vox, _ = _lung_mask_full(hu)
    core = _ndi.binary_erosion(lungs_vox, iterations=3)
    kk, jj, ii = np.nonzero(core)
    ci = hu.shape[2] / 2
    left, right = ii < ci, ii >= ci
    li, lj = int(np.median(ii[left])), int(np.median(jj[left]))
    ri, rj = int(np.median(ii[right])), int(np.median(jj[right]))
    kc = int(np.median(kk))
    return (li, lj), (ri, rj), kc


@pytest.fixture(scope="module")
def injected_patch_case(tmp_path_factory):
    """A phantom with a GAN-like patch injected into one lung.

    The patch is a low-autocorrelation, slice-smooth field: a near-constant HU
    value with a gently low-pass in-plane variation, repeated identically across
    every slice in the patch's k-range. That mimics a generative edit — lower
    in-plane autocorrelation and flatter slice-to-slice differences than real
    reconstruction noise. The patch sits deep in one lung (away from the lung
    boundary and the mask erosion). A deterministic seed keeps it reproducible.

    Returns ``(result, patch_region, clean_region)`` where each region is a
    tuple of three ``slice`` objects ``(ks, js, is_)`` on the voxel grid; the
    clean region mirrors the patch into the opposite lung at the same k and j.
    """
    from scipy import ndimage as _ndi

    hu = phantom(shape=PATCH_PHANTOM_SHAPE, seed=PATCH_SEED).astype(np.int16)
    (li, lj), (ri, rj), kc = _lung_core_centres(hu)

    hk, hj, hi = _PATCH_HK, _PATCH_HJ, _PATCH_HI
    ks = slice(kc - hk, kc + hk)
    patch_js = slice(lj - hj, lj + hj)
    patch_is = slice(li - hi, li + hi)

    # Slice-smooth, low-autocorrelation field: identical on every k slice (zero
    # slice-to-slice difference) and spatially low-pass in-plane (low lag-1
    # autocorrelation relative to the phantom's white Gaussian noise).
    rng = np.random.default_rng(PATCH_SEED + 100)
    smooth = _ndi.gaussian_filter(
        rng.normal(0.0, 3.0, (2 * hj, 2 * hi)).astype(np.float32), sigma=4.0
    )
    patch = -850.0 + smooth[None, :, :]  # broadcast identically across k

    hu_edit = hu.astype(np.float32)
    hu_edit[ks, patch_js, patch_is] = patch
    hu_edit = np.clip(np.rint(hu_edit), -1024, 3000).astype(np.int16)

    out_dir = tmp_path_factory.mktemp("injected_patch_series")
    series_dir = write_series(hu_edit, str(out_dir))
    result = run_physics(series_dir)

    clean_js = slice(rj - hj, rj + hj)
    clean_is = slice(ri - hi, ri + hi)
    return result, (ks, patch_js, patch_is), (ks, clean_js, clean_is)


def test_injected_patch_raises_local_anomaly(injected_patch_case):
    """The injected patch scores higher anomaly than a matched clean lung region.

    A relative comparison (robust to the exact score scale): mean ``anomaly``
    inside the injected, slice-smooth / low-autocorrelation patch exceeds mean
    ``anomaly`` in a mirrored clean in-lung region (Req 2.2, 2.3, 2.4).
    """
    result, patch_region, clean_region = injected_patch_case
    anom = sitk.GetArrayFromImage(result["anomaly"])

    patch_mean = anom[patch_region].mean()
    clean_mean = anom[clean_region].mean()

    assert patch_mean > clean_mean, (
        f"patch anomaly {patch_mean:.3f} did not exceed clean {clean_mean:.3f}"
    )


# ---------------------------------------------------------------------------
# 6.2  Stratified robust z-score test
# ---------------------------------------------------------------------------

def test_stratified_z_scores_each_window_against_its_own_stratum():
    """Each window is z-scored against its own air/tissue stratum, not the pooled set (Req 6.2).

    A tiny tissue-dominant stratum sits at a much higher feature level than the
    air-dominant majority (as an injected solid nodule does against air lung
    parenchyma). Pooling both strata would make the few tissue windows look like
    extreme outliers; the stratified z-score instead compares each tissue window
    against the other tissue windows, so its magnitude stays modest. The air
    windows are unaffected. This pins the two-stratum behaviour the real-data
    fix depends on.
    """
    from ml.physics import _robust_z, _robust_z_stratified

    # Window grid with mostly air-dominant windows around feature value ~0 and a
    # small tissue-dominant cluster around a much larger value ~10.
    feat = np.zeros((2, 4, 4), dtype=np.float32)
    tissue_win = np.zeros((2, 4, 4), dtype=bool)
    lung_win = np.ones((2, 4, 4), dtype=bool)

    rng = np.random.default_rng(0)
    feat[:] = rng.normal(0.0, 1.0, feat.shape).astype(np.float32)
    # Four tissue-dominant windows centred far above the air baseline.
    tissue_cells = [(0, 0, 0), (0, 0, 1), (1, 3, 3), (1, 3, 2)]
    for cell in tissue_cells:
        tissue_win[cell] = True
        feat[cell] += 10.0

    air = lung_win & ~tissue_win

    z_strat = _robust_z_stratified(feat, lung_win, tissue_win)
    z_pooled = _robust_z(feat, lung_win)
    z_air_only = _robust_z(feat, air)  # air stratum baseline alone

    # Air windows take the air-stratum baseline exactly, independent of the
    # tissue cluster, so the stratified result matches the air-only z-score.
    assert np.allclose(z_strat[air], z_air_only[air], atol=1e-5)

    # The tissue windows, compared against their own (tight) stratum, carry a
    # far smaller z-magnitude than when pooled against the air majority, where
    # they read as extreme outliers.
    strat_tissue = np.abs(z_strat[tissue_win]).mean()
    pooled_tissue = np.abs(z_pooled[tissue_win]).mean()
    assert strat_tissue < pooled_tissue


# ---------------------------------------------------------------------------
# 5.6  Lung confinement test (Property 5)
# ---------------------------------------------------------------------------

def test_anomaly_and_mask_confined_to_lungs(phantom_result):
    """``anomaly`` and ``mask`` are exactly 0 wherever ``lungs == 0`` (Property 5).

    The detector may only flag voxels inside the lung mask (Req 2.5, 2.7).
    """
    anom = sitk.GetArrayFromImage(phantom_result["anomaly"])
    mask = sitk.GetArrayFromImage(phantom_result["mask"])
    lungs = sitk.GetArrayFromImage(phantom_result["lungs"])

    outside = lungs == 0
    assert not np.any(anom[outside]), "anomaly nonzero outside the lungs"
    assert not np.any(mask[outside]), "mask nonzero outside the lungs"


# ---------------------------------------------------------------------------
# 5.7  Manual real-data check (non-automated, Req 5.5)
# ---------------------------------------------------------------------------

@pytest.mark.skip(
    reason="Manual real-data check against patient data; not run in CI (Req 5.5)."
)
def test_manual_real_data_check_documentation():
    """Documented manual check against a real CT-GAN scan (never run in CI).

    This is a developer runbook, deliberately skipped so no real patient data is
    touched during automated testing (Req 5.5). To perform the check by hand:

        from ml.physics import run_physics
        result = run_physics("data/ctgan/scans/exp1/4142")

    The scan ``data/ctgan/scans/exp1/4142`` has a known injected nodule at voxel
    ``i=381, j=229, k=150``. Confirm the detector responds there:

    1. Slice ``k=150`` appears in (or is adjacent to) ``result["suspicious_slices"]``.
    2. The ``anomaly`` image in a small neighbourhood of ``(k=150, j=229, i=381)``
       is elevated relative to the lung background on that slice, e.g.::

           import SimpleITK as sitk
           anom = sitk.GetArrayFromImage(result["anomaly"])
           local = anom[145:156, 219:240, 371:392]
           background = anom[150][anom[150] > 0]  # in-lung voxels on the slice
           assert local.max() > background.mean()

    Passing both confirms the physics detector flags a real GAN-injected nodule,
    not just synthetic phantoms.
    """
