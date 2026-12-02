"""Property-based tests for candidate scoring order and length.

Covers task 2.2 of the forensics-ai spec: ``score_candidates`` in
``ml/infer.py``.

Property (from design.md "Correctness Properties"):

- **Property 1: Scores match centres in count and order** - Validates Requirements 1.1
  *For any* volume and *any* list of candidate centres, ``score_candidates``
  returns a list of the same length, where element ``n`` is the probability
  (a float in ``[0, 1]``) for centre ``n``; the empty centre list yields the
  empty score list.

To keep the property fast (>= 100 iterations) and independent of the exact
trained weights, the design's cached-builder seam (``_build_scored_model``) is
stubbed with a deterministic tiny model. The stub maps each normalised cube to a
fixed 2-class logit pair derived from the cube's mean, so the softmax channel-1
probability is well defined, in ``[0, 1]``, and deterministic per cube. This
exercises the real ``score_candidates`` plumbing (empty-list short-circuit,
``extract_cube`` + ``ml.train.normalise``, single batched forward, input-order
alignment) without loading ``ml/models/best.pt``.

Index convention (design.md): arrays are ``(K, J, I)`` and voxel centres are
``(i, j, k)`` tuples, so array indexing is ``arr[k, j, i]``.
"""
from __future__ import annotations

import numpy as np
import torch
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

import ml.infer as infer
from ml.infer import CROP, score_candidates
from ml.train import normalise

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


class _TinyScorer(torch.nn.Module):
    """Deterministic stand-in for the trained classifier.

    Reduces each ``(N, 1, 64, 64, 64)`` input to the per-sample mean and emits a
    fixed 2-class logit pair ``(0, mean)``. The forward is order-preserving
    (row ``n`` of the output depends only on row ``n`` of the input), so it is a
    faithful stub for checking that ``score_candidates`` keeps scores aligned
    1:1 with the input centres. Softmax channel 1 is a plain float in ``[0, 1]``.
    """

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        means = x.flatten(start_dim=1).mean(dim=1)       # (N,)
        zeros = torch.zeros_like(means)
        return torch.stack([zeros, means], dim=1)        # (N, 2)


def _expected_probs(vol_hu, centres):
    """Recompute probabilities independently from the stub's definition.

    Mirrors ``score_candidates``' own pipeline (extract -> normalise -> stack ->
    softmax channel 1) so the test pins down both the values and their order.
    """
    cubes = [normalise(infer.extract_cube(vol_hu, c)) for c in centres]
    x = torch.from_numpy(np.stack(cubes)[:, None]).float()
    logits = _TinyScorer()(x)
    return [float(p) for p in torch.softmax(logits, dim=1)[:, 1]]


# ---------------------------------------------------------------------------
# Property 1: Scores match centres in count and order (Req 1.1)
# ---------------------------------------------------------------------------

@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_scores_match_centres_count_and_order(shape, data):
    """Feature: forensics-ai, Property 1: Scores match centres in count and order.

    For any volume and any non-empty list of centres, ``score_candidates``
    returns one float per centre, in the same order, each in ``[0, 1]``.

    Validates Requirements 1.1.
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
    # Centres may sit anywhere, including beyond the edges (extract_cube pads).
    centres = data.draw(
        st.lists(
            st.tuples(
                st.integers(-CROP, I + CROP),   # i
                st.integers(-CROP, J + CROP),   # j
                st.integers(-CROP, K + CROP),   # k
            ),
            min_size=1,
            max_size=10,
        ),
        label="centres",
    )

    # Stub the cached-builder seam with the deterministic tiny model, and pass a
    # dummy ckpt so the real checkpoint is never loaded.
    original = infer._build_scored_model
    infer._build_scored_model = lambda ckpt: _TinyScorer()
    try:
        probs = score_candidates(vol, centres, ckpt={})
    finally:
        infer._build_scored_model = original

    # Count: one score per centre.
    assert len(probs) == len(centres)

    # Type and range: every score is a plain float in [0, 1].
    for p in probs:
        assert isinstance(p, float)
        assert 0.0 <= p <= 1.0

    # Order: element n is the probability for centre n (independent recompute).
    expected = _expected_probs(vol, centres)
    assert probs == expected

    # Order sensitivity: a permutation of the centres permutes the scores the
    # same way, confirming the 1:1 alignment is positional, not coincidental.
    if len(centres) >= 2:
        perm = list(reversed(centres))
        infer._build_scored_model = lambda ckpt: _TinyScorer()
        try:
            probs_perm = score_candidates(vol, perm, ckpt={})
        finally:
            infer._build_scored_model = original
        assert probs_perm == list(reversed(probs))


# ---------------------------------------------------------------------------
# Property 1 (edge): empty centres -> empty scores, with no model load (Req 1.1)
# ---------------------------------------------------------------------------

@given(shape=SHAPES, data=st.data())
@PROP_SETTINGS
def test_empty_centres_yield_empty_scores_without_loading_model(shape, data):
    """Feature: forensics-ai, Property 1 (edge): empty centres yield empty scores.

    An empty centre list yields the empty score list, and ``score_candidates``
    short-circuits before touching the model: neither ``_load_checkpoint`` nor
    ``_build_scored_model`` is invoked.

    Validates Requirements 1.1.
    """
    vol = data.draw(
        hnp.arrays(
            np.float32,
            shape,
            elements=st.floats(-1000.0, 2000.0, width=32, allow_nan=False, allow_infinity=False),
        ),
        label="vol",
    )

    calls: list[str] = []

    def _boom_load(path=infer.CKPT_PATH):
        calls.append("load")
        raise AssertionError("_load_checkpoint must not be called for empty centres")

    def _boom_build(ckpt):
        calls.append("build")
        raise AssertionError("_build_scored_model must not be called for empty centres")

    orig_load, orig_build = infer._load_checkpoint, infer._build_scored_model
    infer._load_checkpoint = _boom_load
    infer._build_scored_model = _boom_build
    try:
        probs = score_candidates(vol, [])
    finally:
        infer._load_checkpoint = orig_load
        infer._build_scored_model = orig_build

    assert probs == []
    assert calls == []
