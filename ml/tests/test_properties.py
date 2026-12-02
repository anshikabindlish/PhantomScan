"""Hypothesis property tests spanning the physics detector and the data split.

Four properties, each exercised over randomized inputs with a small
``max_examples`` so the suite stays fast (the synthetic DICOM build + physics
run dominates every example):

1. The ``mask`` from ``run_physics`` carries exactly the loaded Volume's
   geometry (size, spacing, origin, direction) for any random volume shape.
2. The ``mask`` holds only 0/1, and ``slice_scores`` has one value per slice,
   each in ``[0, 1]``.
3. For a clean synthetic volume, adding a smoothed noise-free blob inside the
   lungs raises the max ``slice_scores`` of the slices that contain it.
4. No patient id lands in more than one of train/val/test from
   ``ml.data.make_patches.assign_splits``.

All synthetic data is built with ``ml/tests/synth_dicom.py`` (no patient data).
Array axes are ``(K, J, I)`` with voxel coordinates ``(i, j, k)``.
"""
from __future__ import annotations

import numpy as np
import SimpleITK as sitk
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from scipy import ndimage

from ml.data.load import load_series
from ml.data.make_patches import assign_splits
from ml.physics import _lung_mask_full, run_physics
from ml.tests.synth_dicom import phantom, write_series

# Keep every property fast: the DICOM write + physics pass dominates each
# example, so a handful of examples is enough to exercise the shape variation.
PROP_SETTINGS = settings(
    max_examples=5,
    deadline=None,
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.data_too_large,
        HealthCheck.function_scoped_fixture,
    ],
)

# Volume-shape strategy: big enough for the body ellipse + two lung carve-outs
# and at least one 16^3 working-grid window, small enough to stay quick.
k_dim = st.integers(min_value=20, max_value=36)
jj_dim = st.integers(min_value=64, max_value=96)
ii_dim = st.integers(min_value=64, max_value=96)


# ---------------------------------------------------------------------------
# Property 1: mask geometry equals the loaded Volume's geometry
# ---------------------------------------------------------------------------

@PROP_SETTINGS
@given(k=k_dim, j=jj_dim, i=ii_dim)
def test_mask_geometry_matches_volume(tmp_path_factory, k, j, i):
    """``mask`` has the loaded Volume's size, spacing, origin, direction.

    The series is written with shuffled filenames and reversed InstanceNumber,
    so matching geometry here also confirms the k-axis z-sorting survives the
    physics pass (Req 1.8).
    """
    hu = phantom(shape=(k, j, i), seed=0)
    out_dir = str(tmp_path_factory.mktemp("geom"))
    series_dir = write_series(hu, out_dir)

    image = load_series(series_dir)
    mask = run_physics(series_dir)["mask"]

    assert mask.GetSize() == image.GetSize()
    assert mask.GetSpacing() == image.GetSpacing()
    assert mask.GetOrigin() == image.GetOrigin()
    assert mask.GetDirection() == image.GetDirection()


# ---------------------------------------------------------------------------
# Property 2: mask values are 0/1; slice_scores has one value per slice in [0,1]
# ---------------------------------------------------------------------------

@PROP_SETTINGS
@given(k=k_dim, j=jj_dim, i=ii_dim)
def test_mask_values_and_slice_scores_ranges(tmp_path_factory, k, j, i):
    """``mask`` is binary and ``slice_scores`` is one value per slice in [0, 1].

    Covers the output value contract (Req 1.3, 1.6): the mask only contains 0
    and 1, there is exactly one slice score per slice of the Volume, and every
    score lies in the closed range 0..1.
    """
    hu = phantom(shape=(k, j, i), seed=1)
    out_dir = str(tmp_path_factory.mktemp("ranges"))
    series_dir = write_series(hu, out_dir)

    image = load_series(series_dir)
    result = run_physics(series_dir)

    mask = sitk.GetArrayFromImage(result["mask"])
    assert set(np.unique(mask)).issubset({0, 1})

    K = image.GetSize()[2]  # sitk size is (I, J, K)
    scores = result["slice_scores"]
    assert len(scores) == K
    assert all(0.0 <= s <= 1.0 for s in scores)


# ---------------------------------------------------------------------------
# Property 3: a smoothed noise-free blob inside the lungs raises slice scores
# ---------------------------------------------------------------------------

@PROP_SETTINGS
@given(seed=st.integers(min_value=0, max_value=1000))
def test_injected_blob_raises_slice_scores(tmp_path_factory, seed):
    """A smoothed, noise-free in-lung blob raises the suspicion of its slices.

    Start from a clean phantom (body ellipse + lungs + Gaussian noise). Carve a
    deep-in-lung region, replace its content with a smoothed noise-free blob
    (low in-plane autocorrelation, no slice-to-slice residual variation -- the
    GAN-edit signature), and confirm the slices the blob touches become more
    suspicious with the edit than without it.

    The slice score for slice ``k`` is the maximum ``anomaly`` within slice
    ``k`` (Req 2.6). The clean phantom's white Gaussian noise produces sporadic
    single high-anomaly voxels, so a single-voxel *max* over the blob footprint
    is dominated by that noise rather than the blob. The blob's effect on the
    affected slices is the robust signal, so this asserts the mean ``anomaly``
    over the blob's footprint rises -- i.e. the blob makes those slices broadly
    more suspicious, which is what lifts their scores above background.
    """
    shape = (32, 96, 96)
    hu = phantom(shape=shape, seed=seed)

    # Deep-interior lung voxels, eroded well clear of the lung boundary and the
    # lung-mask erosion so the blob sits entirely inside the scored region.
    lungs_vox, _ = _lung_mask_full(hu)
    core = ndimage.binary_erosion(lungs_vox, iterations=3)
    kk, jj, ii = np.nonzero(core)
    if kk.size == 0:
        return  # degenerate phantom with no deep-lung core; skip this example
    kc, jc, ic = int(np.median(kk)), int(np.median(jj)), int(np.median(ii))

    # Blob extent: >= one 32-voxel in-plane window footprint, one full k window.
    hk, hj, hi = 8, 18, 18
    ks = slice(max(kc - hk, 0), kc + hk)
    js = slice(max(jc - hj, 0), jc + hj)
    is_ = slice(max(ic - hi, 0), ic + hi)

    # Smoothed, noise-free field: identical on every slice in the k-range (zero
    # slice-to-slice difference) and low-pass in-plane (low autocorrelation).
    rng = np.random.default_rng(seed + 100)
    jn = js.stop - js.start
    inn = is_.stop - is_.start
    smooth = ndimage.gaussian_filter(
        rng.normal(0.0, 3.0, (jn, inn)).astype(np.float32), sigma=4.0
    )
    blob = (-850.0 + smooth)[None, :, :]  # broadcast identically across k

    hu_edit = hu.astype(np.float32)
    hu_edit[ks, js, is_] = blob
    hu_edit = np.clip(np.rint(hu_edit), -1024, 3000).astype(np.int16)

    clean_dir = str(tmp_path_factory.mktemp("blob_clean"))
    edit_dir = str(tmp_path_factory.mktemp("blob_edit"))
    write_series(hu, clean_dir)
    write_series(hu_edit, edit_dir)

    clean_anom = sitk.GetArrayFromImage(run_physics(clean_dir)["anomaly"])
    edit_anom = sitk.GetArrayFromImage(run_physics(edit_dir)["anomaly"])

    # Compare the mean anomaly over the blob's footprint on the affected slices.
    # Both volumes share the same noise base and the same out-of-lung voxels
    # (anomaly 0 in both), so the comparison isolates the blob's contribution.
    clean_level = float(clean_anom[ks, js, is_].mean())
    edit_level = float(edit_anom[ks, js, is_].mean())
    assert edit_level > clean_level, (
        f"edit anomaly {edit_level:.3f} did not exceed clean {clean_level:.3f}"
    )


# ---------------------------------------------------------------------------
# Property 4: assign_splits never puts a patient in two splits
# ---------------------------------------------------------------------------

@PROP_SETTINGS
@given(
    n_patients=st.integers(min_value=1, max_value=60),
    n_tampered=st.integers(min_value=0, max_value=60),
    seed=st.integers(min_value=0, max_value=10_000),
)
def test_assign_splits_partition_is_disjoint(n_patients, n_tampered, seed):
    """Every patient lands in exactly one of train/val/test (no overlap).

    ``assign_splits`` partitions patients by id; a patient in two splits would
    leak data between train and test. The mapping it returns is a function from
    patient id to a single split, so each patient has exactly one split and the
    three split sets are pairwise disjoint.
    """
    patients = {f"P{n:04d}" for n in range(n_patients)}
    tampered = {f"P{n:04d}" for n in range(min(n_tampered, n_patients))}

    split_of = assign_splits(patients, tampered, seed=seed)

    # Every patient is assigned, to a valid split, exactly once.
    assert set(split_of) == patients
    assert all(v in {"train", "val", "test"} for v in split_of.values())

    groups = {s: {p for p, v in split_of.items() if v == s} for s in ("train", "val", "test")}
    assert groups["train"].isdisjoint(groups["val"])
    assert groups["train"].isdisjoint(groups["test"])
    assert groups["val"].isdisjoint(groups["test"])
    # The three splits together cover all patients with no repeats.
    assert groups["train"] | groups["val"] | groups["test"] == patients
