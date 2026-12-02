"""Property-based tests for candidate generation and cube extraction.

Covers task 1.2 of the forensics-ai spec: the already-implemented
``candidate_centres``, ``_dedup_and_cap`` and ``extract_cube`` helpers in
``ml/infer.py``. Only the pure geometry/aggregation behaviour is exercised here;
no model, ``torch`` or ``monai`` import is involved, matching the design's claim
that ``import ml.infer`` never pulls in the deep-learning stack.

Properties (from design.md "Correctness Properties"):

- **Property 2: Anomaly-peak candidates lie inside the lungs** - Validates Requirements 1.2
- **Property 3: Candidate count is capped** (<= 32) - Validates Requirements 1.3
- **Property 4: Retained candidates are well separated** (>= 24 voxels) - Validates Requirements 1.4
- **Property 5: Cube extraction is fixed-size with edge padding** - Validates Requirements 1.5

Index convention (design.md): arrays are ``(K, J, I)`` and voxel centres are
``(i, j, k)`` tuples, so array indexing is ``arr[k, j, i]``.
"""
from __future__ import annotations

import numpy as np
import SimpleITK as sitk
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from ml.infer import (
    MAX_CANDIDATES,
    MIN_SEP,
    CROP,
    PAD_HU,
    _dedup_and_cap,
    _dist,
    candidate_centres,
    extract_cube,
)

# Keep every property to the required minimum of 100 iterations.
PROP_SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

# Small (K, J, I) grids keep the suite fast while still exercising the edges.
SHAPES = st.tuples(
    st.integers(min_value=4, max_value=20),   # K
    st.integers(min_value=4, max_value=20),   # J
    st.integers(min_value=4, max_value=20),   # I
)


def _make_physics(mask: np.ndarray, anomaly: np.ndarray, lungs: np.ndarray) -> dict:
    """Wrap raw ``(K, J, I)`` arrays as a physics-like dict of SimpleITK images.

    ``candidate_centres`` only reads ``mask``, ``anomaly`` and ``lungs`` via
    ``sitk.GetArrayFromImage``, so geometry (spacing/origin/direction) is
    irrelevant here and left at the default identity.
    """
    return {
        "mask": sitk.GetImageFromArray(mask.astype(np.uint8)),
        "anomaly": sitk.GetImageFromArray(anomaly.astype(np.float32)),
        "lungs": sitk.GetImageFromArray(lungs.astype(np.uint8)),
    }


# ---------------------------------------------------------------------------
# Property 2: Anomaly-peak candidates lie inside the lungs (Req 1.2)
# ---------------------------------------------------------------------------

@given(
    shape=SHAPES,
    data=st.data(),
)
@PROP_SETTINGS
def test_anomaly_peak_candidates_lie_in_lungs(shape, data):
    """Feature: forensics-ai, Property 2: Anomaly-peak candidates lie inside the lungs.

    With an empty physics mask (so the component-centroid source produces
    nothing), every candidate ``candidate_centres`` returns comes from the
    in-lung anomaly-peak source. Each such centre must sit at a voxel where the
    lungs mask is set. ``_dedup_and_cap`` only drops candidates, never invents
    new ones, so the in-lung guarantee survives the cap.

    Validates Requirements 1.2.
    """
    K, J, I = shape
    # Empty mask => no connected-component centroids, isolating the anomaly
    # source whose candidates are the subject of this property.
    mask = np.zeros(shape, dtype=np.uint8)

    # A random lung mask: at least one lung voxel so there is something to find.
    lungs = data.draw(
        hnp.arrays(np.uint8, shape, elements=st.integers(0, 1)),
        label="lungs",
    )
    if lungs.sum() == 0:
        lungs[0, 0, 0] = 1

    # Strictly positive anomaly so in-lung peaks are real candidates (the
    # implementation stops at values <= 0).
    anomaly = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(0.0625, 1.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="anomaly",
    )

    physics = _make_physics(mask, anomaly, lungs)
    centres = candidate_centres(physics)

    lungs_bool = lungs.astype(bool)
    for (i, j, k) in centres:
        # Index must be in-bounds and land on a set lung voxel (arr[k, j, i]).
        assert 0 <= i < I and 0 <= j < J and 0 <= k < K, (i, j, k)
        assert lungs_bool[k, j, i], f"candidate {(i, j, k)} is not in the lungs"


# ---------------------------------------------------------------------------
# Property 3: Candidate count is capped (Req 1.3)
# ---------------------------------------------------------------------------

@given(
    shape=SHAPES,
    data=st.data(),
)
@PROP_SETTINGS
def test_candidate_count_capped(shape, data):
    """Feature: forensics-ai, Property 3: Candidate count is capped.

    For any physics result, ``candidate_centres`` returns at most
    ``MAX_CANDIDATES`` (32) centres, regardless of how many anomaly peaks or
    mask components exist.

    Validates Requirements 1.3.
    """
    mask = data.draw(
        hnp.arrays(np.uint8, shape, elements=st.integers(0, 1)),
        label="mask",
    )
    lungs = data.draw(
        hnp.arrays(np.uint8, shape, elements=st.integers(0, 1)),
        label="lungs",
    )
    anomaly = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(0.0, 1.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="anomaly",
    )

    physics = _make_physics(mask, anomaly, lungs)
    centres = candidate_centres(physics)

    assert len(centres) <= MAX_CANDIDATES


# ---------------------------------------------------------------------------
# Property 4: Retained candidates are well separated (Req 1.4)
# ---------------------------------------------------------------------------

@given(
    shape=SHAPES,
    data=st.data(),
)
@PROP_SETTINGS
def test_retained_candidates_well_separated(shape, data):
    """Feature: forensics-ai, Property 4: Retained candidates are well separated.

    Every pair of returned candidate centres is at least ``MIN_SEP`` (24)
    voxels apart (Euclidean distance over ``(i, j, k)``).

    Validates Requirements 1.4.
    """
    mask = data.draw(
        hnp.arrays(np.uint8, shape, elements=st.integers(0, 1)),
        label="mask",
    )
    lungs = data.draw(
        hnp.arrays(np.uint8, shape, elements=st.integers(0, 1)),
        label="lungs",
    )
    anomaly = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(0.0, 1.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="anomaly",
    )

    physics = _make_physics(mask, anomaly, lungs)
    centres = candidate_centres(physics)

    for a_idx in range(len(centres)):
        for b_idx in range(a_idx + 1, len(centres)):
            d = _dist(centres[a_idx], centres[b_idx])
            assert d >= MIN_SEP, f"{centres[a_idx]} and {centres[b_idx]} are only {d:.2f} apart"


@given(
    # A plain list of (score, (i, j, k)) candidates, coordinates in a cube large
    # enough that the >=24 separation is a real constraint.
    scored=st.lists(
        st.tuples(
            st.floats(0.0, 1.0, allow_nan=False, allow_infinity=False),
            st.tuples(
                st.integers(0, 80),
                st.integers(0, 80),
                st.integers(0, 80),
            ),
        ),
        min_size=0,
        max_size=400,
    ),
)
@PROP_SETTINGS
def test_dedup_and_cap_separation_and_cap(scored):
    """Feature: forensics-ai, Property 3 + 4 on the greedy selector directly.

    ``_dedup_and_cap`` applied to an arbitrary scored candidate list keeps at
    most ``MAX_CANDIDATES`` centres, every retained pair is at least ``MIN_SEP``
    apart, and every kept centre came from the input.

    Validates Requirements 1.3, 1.4.
    """
    inputs = {c for _, c in scored}
    kept = _dedup_and_cap(list(scored))

    assert len(kept) <= MAX_CANDIDATES
    for c in kept:
        assert c in inputs
    for a_idx in range(len(kept)):
        for b_idx in range(a_idx + 1, len(kept)):
            assert _dist(kept[a_idx], kept[b_idx]) >= MIN_SEP


# ---------------------------------------------------------------------------
# Property 5: Cube extraction is fixed-size with edge padding (Req 1.5)
# ---------------------------------------------------------------------------

@given(
    shape=SHAPES,
    data=st.data(),
)
@PROP_SETTINGS
def test_extract_cube_shape_padding_and_mapping(shape, data):
    """Feature: forensics-ai, Property 5: Cube extraction is fixed-size with edge padding.

    For any volume and any centre (including centres at or beyond the edges),
    ``extract_cube`` returns a ``(64, 64, 64)`` float32 array where every
    position mapping outside the volume equals ``PAD_HU`` (-1024) and every
    in-volume position equals the corresponding volume voxel. The centre also
    maps to the cube's central voxel ``[32, 32, 32]``.

    Validates Requirements 1.5.
    """
    K, J, I = shape
    vol = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            # Distinct, finite values well away from PAD_HU so an in-volume copy
            # can never be confused with a pad value.
            elements=st.floats(-900.0, 2000.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="vol",
    )

    # Draw a centre that may sit anywhere, including far outside the volume, so
    # the padding path (partial and total non-overlap) is exercised.
    centre = data.draw(
        st.tuples(
            st.integers(-CROP, I + CROP),   # i
            st.integers(-CROP, J + CROP),   # j
            st.integers(-CROP, K + CROP),   # k
        ),
        label="centre",
    )
    i, j, k = centre

    cube = extract_cube(vol, centre)

    assert cube.shape == (CROP, CROP, CROP)
    assert cube.dtype == np.float32

    half = CROP // 2
    # Reference cube built independently with explicit per-voxel mapping.
    expected = np.full((CROP, CROP, CROP), PAD_HU, dtype=np.float32)
    for ck in range(CROP):
        vk = k - half + ck
        if not (0 <= vk < K):
            continue
        for cj in range(CROP):
            vj = j - half + cj
            if not (0 <= vj < J):
                continue
            for ci in range(CROP):
                vi = i - half + ci
                if 0 <= vi < I:
                    expected[ck, cj, ci] = vol[vk, vj, vi]

    assert np.array_equal(cube, expected)

    # The centre voxel maps to the cube centre [half, half, half] when in-volume.
    if 0 <= i < I and 0 <= j < J and 0 <= k < K:
        assert cube[half, half, half] == vol[k, j, i]


@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_extract_cube_fully_outside_is_all_pad(shape, data):
    """Feature: forensics-ai, Property 5 (edge): a centre far outside yields an all-pad cube.

    A centre placed far enough beyond the volume that the ``[c-32, c+32)`` span
    cannot overlap any axis gives a cube that is entirely ``PAD_HU``.

    Validates Requirements 1.5.
    """
    K, J, I = shape
    vol = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(-900.0, 2000.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="vol",
    )
    # Push the centre well past the far edge on every axis.
    centre = (I + CROP, J + CROP, K + CROP)
    cube = extract_cube(vol, centre)
    assert cube.shape == (CROP, CROP, CROP)
    assert np.all(cube == PAD_HU)
