# Feature: dicom-mcp-server, Property 4: HU conversion applies rescale with
# DICOM defaults.
from __future__ import annotations

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra.numpy import array_shapes, arrays

from dicom_mcp.clients import hu_statistics

_int16 = arrays(
    dtype=np.int16,
    shape=array_shapes(min_dims=1, max_dims=2, min_side=1, max_side=16),
    elements=st.integers(min_value=-1000, max_value=3000),
)

_slope = st.one_of(st.none(), st.floats(min_value=0.1, max_value=10, allow_nan=False))
_intercept = st.one_of(st.none(), st.floats(min_value=-2000, max_value=2000, allow_nan=False))


@settings(max_examples=150, deadline=None)
@given(stored=_int16, slope=_slope, intercept=_intercept)
def test_hu_conversion_with_defaults(stored, slope, intercept):
    result = hu_statistics(stored, slope, intercept)

    s = 1.0 if slope is None else float(slope)
    i = 0.0 if intercept is None else float(intercept)
    reference = stored.astype(np.float64) * s + i

    assert result.mean_hu == float(np.mean(reference))
    assert result.std_hu == float(np.std(reference))
    assert result.min_hu == float(np.min(reference))
    assert result.max_hu == float(np.max(reference))


def test_hu_defaults_identity():
    stored = np.array([0, 10, 20], dtype=np.int16)
    result = hu_statistics(stored, None, None)
    assert result.mean_hu == 10.0
    assert result.min_hu == 0.0
    assert result.max_hu == 20.0
