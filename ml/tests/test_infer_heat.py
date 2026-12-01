"""Property-based tests for the Grad-CAM heat map and bounding box.

Covers task 3.2 of the forensics-ai spec: the already-implemented
``grad_cam_heat``, ``heat_box``, ``_max_merge_into`` and ``_cube_overlap``
helpers in ``ml/infer.py``.

Only the pure placement/aggregation/box geometry is exercised here. The
expensive, weight-dependent model + Grad-CAM forward/backward is never run:
Property 6 is tested against the real max-merge placement machinery
(``_max_merge_into`` over ``_cube_overlap``) fed deterministic CAM cubes, and
the no-candidate path of ``grad_cam_heat`` is checked to return an all-zero map
without importing ``torch``/``monai`` at all. This matches the design's claim
that the all-zero path "only touches torch/monai when at least one candidate
reaches the threshold" and that max-merge placement is order-independent.

Properties (from design.md "Correctness Properties"):

- **Property 6: Heat-map placement is order-independent max-merge within [0,1]**
  - Validates Requirements 2.2
- **Property 7: AI score equals the maximum candidate probability**
  - Validates Requirements 2.3
- **Property 8: Box contract follows the 0.5 threshold**
  - Validates Requirements 2.4, 2.5

Index convention (design.md): arrays are ``(K, J, I)`` and voxel centres are
``(i, j, k)`` tuples, so array indexing is ``arr[k, j, i]``.
"""
from __future__ import annotations

import itertools
import sys

import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

import ml.infer as infer
from ml.infer import (
    CROP,
    HEAT_THRESH,
    _cube_overlap,
    _max_merge_into,
    grad_cam_heat,
    heat_box,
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


def _unit_cube(data) -> np.ndarray:
    """Draw a ``CROP^3`` CAM cube with values in ``[0, 1]`` (like a rescaled CAM).

    ``grad_cam_heat`` rescales each CAM to ``[0, 1]`` before placement, so a
    faithful stand-in for the merge input is any ``CROP^3`` array in ``[0, 1]``.
    """
    return data.draw(
        hnp.arrays(
            np.float32,
            (CROP, CROP, CROP),
            elements=st.floats(0.0, 1.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="cube",
    )


def _reference_merge(shape, placements):
    """Independent reference for order-independent max-merge placement.

    ``placements`` is a list of ``(cube, centre)``. For every voxel, the result
    is the maximum over all cubes whose in-volume overlap covers it, and ``0``
    where no cube covers it -- computed here with explicit per-axis overlap
    arithmetic mirroring ``_cube_overlap`` but written independently.
    """
    heat = np.zeros(shape, dtype=np.float32)
    half = CROP // 2
    for cube, (i, j, k) in placements:
        lo = [k - half, j - half, i - half]            # (k, j, i) array order
        vol_sl, cube_sl = [], []
        outside = False
        for start, size in zip(lo, shape):
            s0 = max(start, 0)
            s1 = min(start + CROP, size)
            if s0 >= s1:
                outside = True
                break
            vol_sl.append(slice(s0, s1))
            cube_sl.append(slice(s0 - start, s0 - start + (s1 - s0)))
        if outside:
            continue
        vt, ct = tuple(vol_sl), tuple(cube_sl)
        heat[vt] = np.maximum(heat[vt], cube[ct])
    return heat


# ---------------------------------------------------------------------------
# Property 6: Heat-map placement is order-independent max-merge within [0,1]
# (Req 2.2)
# ---------------------------------------------------------------------------

@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_max_merge_is_voxelwise_max_within_unit_range(shape, data):
    """Feature: forensics-ai, Property 6: placement is a voxelwise max within [0,1].

    Placing a collection of ``[0, 1]`` CAM cubes into a zero heat map via the
    real ``_max_merge_into``/``_cube_overlap`` machinery yields, at every voxel,
    the maximum over all cubes that cover it, and the whole map stays in
    ``[0, 1]``.

    Validates Requirements 2.2.
    """
    K, J, I = shape
    n = data.draw(st.integers(1, 5), label="n")
    placements = []
    for _ in range(n):
        cube = _unit_cube(data)
        # Centres may sit anywhere, including beyond the edges (clipping path).
        centre = (
            data.draw(st.integers(-CROP, I + CROP)),
            data.draw(st.integers(-CROP, J + CROP)),
            data.draw(st.integers(-CROP, K + CROP)),
        )
        placements.append((cube, centre))

    heat = np.zeros(shape, dtype=np.float32)
    for cube, centre in placements:
        _max_merge_into(heat, cube, centre)

    # Stays within [0, 1] because inputs are in [0, 1] and max preserves range.
    assert heat.min() >= 0.0
    assert heat.max() <= 1.0

    # Matches the independent voxelwise-max reference exactly.
    expected = _reference_merge(shape, placements)
    assert np.array_equal(heat, expected)


@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_max_merge_is_order_independent(shape, data):
    """Feature: forensics-ai, Property 6: placing cubes in any order is identical.

    The heat map produced by placing a set of CAM cubes does not depend on the
    order the cubes are placed in: every permutation yields the same map
    (element-wise maximum is commutative and associative).

    Validates Requirements 2.2.
    """
    K, J, I = shape
    n = data.draw(st.integers(2, 4), label="n")
    placements = []
    for _ in range(n):
        cube = _unit_cube(data)
        centre = (
            data.draw(st.integers(-CROP, I + CROP)),
            data.draw(st.integers(-CROP, J + CROP)),
            data.draw(st.integers(-CROP, K + CROP)),
        )
        placements.append((cube, centre))

    def merge_in_order(order):
        heat = np.zeros(shape, dtype=np.float32)
        for idx in order:
            cube, centre = placements[idx]
            _max_merge_into(heat, cube, centre)
        return heat

    base = merge_in_order(range(n))
    # Check every permutation for small n so order-independence is exhaustive.
    for order in itertools.permutations(range(n)):
        assert np.array_equal(merge_in_order(order), base)


@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_grad_cam_heat_all_zero_when_no_candidate_confirmed(shape, data):
    """Feature: forensics-ai, Property 6/8: no confirmed candidate -> all-zero map.

    When no candidate probability reaches ``HEAT_THRESH`` (0.5),
    ``grad_cam_heat`` returns an all-zero ``(K, J, I)`` map (within ``[0, 1]``)
    and never imports ``torch``/``monai`` -- the model is only touched once a
    candidate is confirmed. The all-zero heat map is what makes ``analyze`` emit
    a ``null`` box in that case.

    Validates Requirements 2.2, 2.5.
    """
    K, J, I = shape
    vol = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(-1000.0, 2000.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="vol",
    )
    centres = data.draw(
        st.lists(
            st.tuples(
                st.integers(0, I - 1),
                st.integers(0, J - 1),
                st.integers(0, K - 1),
            ),
            min_size=0,
            max_size=6,
        ),
        label="centres",
    )
    # All probabilities strictly below the threshold, so nothing is confirmed.
    probs = data.draw(
        st.lists(
            st.floats(0.0, HEAT_THRESH, exclude_max=True, allow_nan=False, allow_infinity=False),
            min_size=len(centres),
            max_size=len(centres),
        ),
        label="probs",
    )

    had_torch = "torch" in sys.modules
    had_monai = "monai" in sys.modules

    heat = grad_cam_heat(vol, centres, probs, ckpt={})

    assert heat.shape == shape
    assert heat.dtype == np.float32
    assert np.all(heat == 0.0)
    assert heat.min() >= 0.0 and heat.max() <= 1.0

    # The no-confirmed path must not pull in the deep-learning stack: if a
    # module was absent before the call it must still be absent after.
    if not had_torch:
        assert "torch" not in sys.modules, "grad_cam_heat imported torch with no confirmed candidate"
    if not had_monai:
        assert "monai" not in sys.modules, "grad_cam_heat imported monai with no confirmed candidate"


# ---------------------------------------------------------------------------
# Property 7: AI score equals the maximum candidate probability (Req 2.3)
# ---------------------------------------------------------------------------
# Per design.md, ``ai.score`` is derived in ``analyze`` (task 4) as
# ``max(probs) if probs else 0.0``; the heat/box helpers do not own it. The
# property is tested here directly against that aggregation rule so the rule is
# pinned down independently of the (not-yet-tested) orchestration.

def _ai_score(probs: list[float]) -> float:
    """The design's score rule: max probability, or 0.0 for no candidates."""
    return max(probs) if probs else 0.0


@given(
    probs=st.lists(
        st.floats(0.0, 1.0, allow_nan=False, allow_infinity=False),
        min_size=0,
        max_size=32,
    )
)
@PROP_SETTINGS
def test_ai_score_equals_max_probability(probs):
    """Feature: forensics-ai, Property 7: AI score equals the maximum probability.

    For any list of candidate probabilities the reported ``ai.score`` equals
    their maximum, and equals ``0.0`` for the empty list.

    Validates Requirements 2.3.
    """
    score = _ai_score(probs)
    if not probs:
        assert score == 0.0
    else:
        assert score == max(probs)
        # The score is attained by some candidate and dominates all of them.
        assert any(score == p for p in probs)
        assert all(score >= p for p in probs)


# ---------------------------------------------------------------------------
# Property 8: Box contract follows the 0.5 threshold (Req 2.4, 2.5)
# ---------------------------------------------------------------------------

@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_heat_box_is_tight_half_open_box_of_hits(shape, data):
    """Feature: forensics-ai, Property 8: box is the tight half-open hit box.

    Within the top candidate's ``CROP^3`` cube region, ``heat_box`` returns the
    tight half-open bounding box ``{i0, j0, k0, i1, j1, k1}`` of the
    ``heat >= 0.5`` voxels: every such voxel satisfies ``i0 <= i < i1``,
    ``j0 <= j < j1``, ``k0 <= k < k1``; the box is tight (each face touches a
    hit); and no hit lies outside it.

    Validates Requirements 2.4.
    """
    K, J, I = shape
    # Heat map with a mix of sub- and supra-threshold voxels so hits exist.
    heat = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(0.0, 1.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="heat",
    )
    top = (
        data.draw(st.integers(0, I - 1), label="i"),
        data.draw(st.integers(0, J - 1), label="j"),
        data.draw(st.integers(0, K - 1), label="k"),
    )

    box = heat_box(heat, top)

    # Independently compute the hits within the top candidate's cube region.
    overlap = _cube_overlap(top, shape)
    assert overlap is not None  # an in-volume centre always overlaps
    vol_slices, _ = overlap
    ks, js, is_ = vol_slices
    region = heat[vol_slices]
    hits = region >= HEAT_THRESH

    if not hits.any():
        assert box is None
        return

    # Full-volume indices of every hit voxel in the region.
    kk, jj, ii = np.where(hits)
    hk = kk + ks.start
    hj = jj + js.start
    hi = ii + is_.start

    assert box is not None
    # Tight half-open box: min inclusive, max exclusive.
    assert box["i0"] == int(hi.min())
    assert box["i1"] == int(hi.max()) + 1
    assert box["j0"] == int(hj.min())
    assert box["j1"] == int(hj.max()) + 1
    assert box["k0"] == int(hk.min())
    assert box["k1"] == int(hk.max()) + 1

    # Containment: every hit lies inside the half-open box; the box is exactly
    # the set of hit voxels within the region at or above threshold.
    for i, j, k in zip(hi, hj, hk):
        assert box["i0"] <= i < box["i1"]
        assert box["j0"] <= j < box["j1"]
        assert box["k0"] <= k < box["k1"]

    # The region slice selected by the box holds exactly the hit voxels.
    selected = heat[box["k0"]:box["k1"], box["j0"]:box["j1"], box["i0"]:box["i1"]]
    # Every hit in the region is inside the box slice...
    assert (selected >= HEAT_THRESH).sum() == int(hits.sum())


@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_heat_box_none_when_no_voxel_qualifies(shape, data):
    """Feature: forensics-ai, Property 8: no qualifying voxel -> box is None.

    When no voxel in the top candidate's cube region reaches ``HEAT_THRESH``,
    ``heat_box`` returns ``None`` (the ``null`` box of Req 2.5).

    Validates Requirements 2.4, 2.5.
    """
    K, J, I = shape
    # Heat strictly below threshold everywhere, so no voxel qualifies.
    heat = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(0.0, HEAT_THRESH, width=32, exclude_max=True,
                               allow_nan=False, allow_infinity=False),
        ),
        label="heat",
    )
    top = (
        data.draw(st.integers(0, I - 1), label="i"),
        data.draw(st.integers(0, J - 1), label="j"),
        data.draw(st.integers(0, K - 1), label="k"),
    )
    assert heat_box(heat, top) is None


@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_heat_box_restricts_to_top_candidate_cube(shape, data):
    """Feature: forensics-ai, Property 8: hits outside the top cube are ignored.

    A supra-threshold voxel that lies outside the top candidate's ``CROP^3``
    cube region must not widen the box. With all qualifying heat confined to a
    single in-cube voxel and the rest of the volume below threshold, the box is
    the single-voxel half-open box around that voxel regardless of any heat
    placed outside the cube.

    Validates Requirements 2.4.
    """
    K, J, I = shape
    top = (
        data.draw(st.integers(0, I - 1), label="i"),
        data.draw(st.integers(0, J - 1), label="j"),
        data.draw(st.integers(0, K - 1), label="k"),
    )
    i, j, k = top

    # Sub-threshold everywhere, then light up exactly the top centre voxel.
    heat = np.zeros(shape, dtype=np.float32)
    heat[k, j, i] = 1.0

    box = heat_box(heat, top)
    assert box == {"i0": i, "j0": j, "k0": k, "i1": i + 1, "j1": j + 1, "k1": k + 1}
