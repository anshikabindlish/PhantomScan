"""Example and property tests for ``analyze`` (task 4.2 of forensics-ai).

Covers the ``analyze(scan_dir, ai, out_dir)`` orchestration in ``ml/analyze.py``
against the two design properties that task 4.2 references:

- **Property 9: Off mode is physics-only and model-free**
  - Validates Requirements 3.4, 3.5, 5.4
- **Property 10: Findings match the API contract and the mask copies Volume geometry**
  - Validates Requirements 3.1, 3.3, 3.6, 5.2, 5.3

Both properties are exercised on a small synthetic DICOM series written by the
existing ``ml/tests/synth_dicom.py`` helper (``write_series`` + ``phantom``),
which deliberately shuffles filenames and reverses ``InstanceNumber`` so passing
these assertions also confirms correct z-sorting. The series is kept small
(``phantom((24, 64, 64))``) so the suite stays fast -- the 90s / 300-slice
budget (Requirement 6.1) is a production target validated on real scans, not a
test target.

The AI-on path would require loading the trained model and running Grad-CAM,
which is expensive and weight-dependent; the pieces that feed the findings/mask
(candidate generation, scoring, Grad-CAM) already have their own property tests
(tasks 1.2, 2.2, 3.2). The analyze-level properties here therefore focus on the
API contract, the geometry copy, and the off-path model-free guarantee, with the
AI branch covered deterministically by patching ``score_candidates`` /
``grad_cam_heat`` with stand-ins so no real model load is needed.

Index convention (design.md): arrays are ``(K, J, I)`` and every box/mask
coordinate is a voxel index ``(i, j, k)`` so array indexing is ``arr[k, j, i]``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import numpy as np
import SimpleITK as sitk
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import ml.analyze as analyze_mod
import ml.infer as infer
from ml.analyze import CKPT_PATH, analyze
from ml.tests.synth_dicom import phantom, write_series

# Keep every property to the required minimum of 100 iterations. The synthetic
# series build + physics run dominates each example, so the volume stays small.
PROP_SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large, HealthCheck.function_scoped_fixture],
)

# A small phantom: big enough for a body ellipse + two lungs, small enough that
# building and physics-scoring the series is quick (used across examples).
SMALL_SHAPE = (24, 64, 64)

# Exact API contract from .kiro/steering/api.md.
PHYSICS_KEYS = {"slice_scores", "suspicious_slices"}
AI_KEYS = {"status", "score", "box"}
BOX_KEYS = {"i0", "j0", "k0", "i1", "j1", "k1"}


def _write_scan(out_dir: str, shape=SMALL_SHAPE, seed: int = 0) -> str:
    """Write a small synthetic DICOM series and return the series directory."""
    hu = phantom(shape=shape, seed=seed)
    return write_series(hu, out_dir)


def _assert_findings_contract(findings: dict) -> None:
    """Assert ``findings`` has exactly the api.md physics/ai structure."""
    assert set(findings) == {"physics", "ai"}, findings.keys()

    physics = findings["physics"]
    assert set(physics) == PHYSICS_KEYS, physics.keys()
    assert isinstance(physics["slice_scores"], list)
    assert all(isinstance(s, float) for s in physics["slice_scores"])
    assert isinstance(physics["suspicious_slices"], list)
    assert all(isinstance(s, int) for s in physics["suspicious_slices"])

    ai = findings["ai"]
    assert set(ai) == AI_KEYS, ai.keys()
    assert ai["status"] in {"ok", "experimental", "off"}
    assert isinstance(ai["score"], float)
    assert 0.0 <= ai["score"] <= 1.0

    box = ai["box"]
    assert box is None or (isinstance(box, dict) and set(box) == BOX_KEYS)
    if isinstance(box, dict):
        for key in BOX_KEYS:
            assert isinstance(box[key], int), (key, box[key])
        # Half-open box: inclusive min <= exclusive max on every axis.
        assert box["i0"] <= box["i1"]
        assert box["j0"] <= box["j1"]
        assert box["k0"] <= box["k1"]


def _geometry(image: sitk.Image):
    """Return a hashable tuple of (size, spacing, origin, direction)."""
    return (
        tuple(image.GetSize()),
        tuple(image.GetSpacing()),
        tuple(image.GetOrigin()),
        tuple(image.GetDirection()),
    )


# ---------------------------------------------------------------------------
# Property 10: Findings match the API contract and the mask copies Volume
# geometry (Req 3.1, 3.3, 3.6, 5.2, 5.3)
# ---------------------------------------------------------------------------

def test_findings_contract_and_mask_geometry_off_mode(tmp_path):
    """Feature: forensics-ai, Property 10 (off mode): findings contract + mask geometry.

    Running ``analyze`` on the synthetic series with ``ai="off"`` returns
    findings with exactly the api.md ``physics``/``ai`` structure and a mask
    path string; the written ``mask.nrrd`` is uint8 with values in ``{0, 1}``
    and copies the Volume's exact size, spacing, origin and direction. In off
    mode ``heat`` is all-zero, so the mask equals the physics mask.

    Validates Requirements 3.1, 3.3, 3.6, 5.2, 5.3.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    findings, mask_path = analyze(scan_dir, ai="off", out_dir=out_dir)

    _assert_findings_contract(findings)
    assert isinstance(mask_path, str)
    assert os.path.exists(mask_path)

    # physics.slice_scores has length K; suspicious_slices are ascending k.
    from ml.physics import run_physics

    physics = run_physics(scan_dir)
    volume_image = physics["mask"]
    assert len(findings["physics"]["slice_scores"]) == volume_image.GetSize()[2]
    susp = findings["physics"]["suspicious_slices"]
    assert susp == sorted(susp)

    # Mask geometry copies the Volume exactly.
    mask_img = sitk.ReadImage(mask_path)
    assert _geometry(mask_img) == _geometry(volume_image)

    mask_arr = sitk.GetArrayFromImage(mask_img)
    assert mask_arr.dtype == np.uint8
    assert set(np.unique(mask_arr).tolist()) <= {0, 1}

    # Off mode => mask equals the physics mask exactly (heat is all-zero).
    phys_mask = sitk.GetArrayFromImage(physics["mask"]).astype(np.uint8)
    assert np.array_equal(mask_arr, phys_mask)


def test_findings_written_to_json_matches_return(tmp_path):
    """Feature: forensics-ai, Property 10 (persistence): findings.json mirrors the return.

    The ``findings.json`` written beside ``mask.nrrd`` parses as JSON and equals
    the returned findings dict, so the on-disk contract matches the in-memory
    one (Requirements 3.1, 3.6, 5.2).
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    findings, mask_path = analyze(scan_dir, ai="off", out_dir=out_dir)

    findings_path = os.path.join(os.path.dirname(mask_path), "findings.json")
    assert os.path.exists(findings_path)
    with open(findings_path, encoding="utf-8") as fh:
        on_disk = json.load(fh)

    _assert_findings_contract(on_disk)
    assert on_disk == findings


class _StubModel:
    """Placeholder returned by a patched ``_build_scored_model``.

    The AI-branch property below patches ``score_candidates`` and
    ``grad_cam_heat`` directly, so this stub is only here to guarantee that even
    if the builder seam were reached it would not touch the real checkpoint.
    """


@given(
    # A deterministic per-candidate probability profile for the AI branch, plus
    # a seed so each example uses a distinct phantom.
    top_prob=st.floats(0.0, 1.0, allow_nan=False, allow_infinity=False),
    seed=st.integers(0, 2**16 - 1),
)
@PROP_SETTINGS
def test_findings_contract_and_mask_geometry_ai_branch(tmp_path_factory, top_prob, seed):
    """Feature: forensics-ai, Property 10: findings contract + mask geometry (AI branch).

    For a loadable scan and the AI mode (checkpoint present is simulated by a
    patched checkpoint loader), ``analyze`` returns findings with exactly the
    api.md structure and a mask whose geometry copies the Volume's. The scoring
    and Grad-CAM stages are replaced by deterministic stand-ins so the property
    runs 100+ iterations without loading the trained model: ``score_candidates``
    returns a single probability and ``grad_cam_heat`` paints a block of heat
    only when that probability is ``>= 0.5``. The mask must then equal
    ``physics_mask OR (heat >= 0.5)`` and the box contract must follow the 0.5
    threshold.

    Validates Requirements 3.1, 3.3, 3.6, 5.2, 5.3.
    """
    tmp_path = tmp_path_factory.mktemp("ai")
    scan_dir = _write_scan(str(tmp_path / "scan"), seed=seed)
    out_dir = str(tmp_path / "out")

    from ml.physics import run_physics

    physics = run_physics(scan_dir)
    volume_image = physics["mask"]
    shape = tuple(reversed(volume_image.GetSize()))  # (K, J, I)
    phys_mask = sitk.GetArrayFromImage(physics["mask"]).astype(np.uint8)

    # A single candidate at a fixed in-volume centre; score = top_prob.
    centre = (shape[2] // 2, shape[1] // 2, shape[0] // 2)  # (i, j, k)

    def _fake_load_checkpoint(path):
        return {"arch": "resnet10", "state_dict": {}}

    def _fake_candidates(phys):
        return [centre]

    def _fake_score(vol_hu, centres, ckpt=None):
        return [float(top_prob)] * len(centres)

    def _fake_heat(vol_hu, centres, probs, ckpt=None):
        heat = np.zeros(vol_hu.shape, dtype=np.float32)
        # Paint a small confirmed block only for prob >= 0.5 candidates.
        for (i, j, k), p in zip(centres, probs):
            if p >= infer.HEAT_THRESH:
                heat[k, j, i] = 1.0
        return heat

    orig = {
        "_load_checkpoint": infer._load_checkpoint,
        "candidate_centres": infer.candidate_centres,
        "score_candidates": infer.score_candidates,
        "grad_cam_heat": infer.grad_cam_heat,
    }
    infer._load_checkpoint = _fake_load_checkpoint
    infer.candidate_centres = _fake_candidates
    infer.score_candidates = _fake_score
    infer.grad_cam_heat = _fake_heat
    try:
        findings, mask_path = analyze(
            scan_dir, ai="experimental", out_dir=out_dir, ckpt_path=__file__
        )
    finally:
        infer._load_checkpoint = orig["_load_checkpoint"]
        infer.candidate_centres = orig["candidate_centres"]
        infer.score_candidates = orig["score_candidates"]
        infer.grad_cam_heat = orig["grad_cam_heat"]

    _assert_findings_contract(findings)

    ai = findings["ai"]
    # Score equals the (single) candidate probability.
    assert ai["score"] == float(top_prob)
    # Status is experimental whenever the model is used (checkpoint present).
    assert ai["status"] == "experimental"
    # Box contract follows the 0.5 threshold.
    if top_prob >= infer.HEAT_THRESH:
        assert ai["box"] is not None
    else:
        assert ai["box"] is None

    # Mask geometry copies the Volume exactly.
    mask_img = sitk.ReadImage(mask_path)
    assert _geometry(mask_img) == _geometry(volume_image)
    mask_arr = sitk.GetArrayFromImage(mask_img)
    assert mask_arr.dtype == np.uint8
    assert set(np.unique(mask_arr).tolist()) <= {0, 1}

    # Mask equals physics_mask OR (heat >= 0.5).
    heat = _fake_heat(
        np.zeros(shape, dtype=np.float32), [centre], [float(top_prob)]
    )
    expected = (phys_mask.astype(bool) | (heat >= infer.HEAT_THRESH)).astype(np.uint8)
    assert np.array_equal(mask_arr, expected)


# ---------------------------------------------------------------------------
# Property 9: Off mode is physics-only and model-free (Req 3.4, 3.5, 5.4)
# ---------------------------------------------------------------------------

def test_off_mode_is_model_free(tmp_path):
    """Feature: forensics-ai, Property 9: off mode is physics-only and model-free.

    With ``ai="off"`` the analyzer must return ``status == "off"``,
    ``score == 0.0``, ``box is None``, an output mask equal to the physics mask,
    and must never load the model. The guarantee is enforced by patching
    ``infer._load_checkpoint``, ``infer.score_candidates``,
    ``infer.grad_cam_heat`` and ``ml.train.build_model`` to raise if called, then
    asserting none of them fire.

    Validates Requirements 3.4, 3.5, 5.4.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    from ml.physics import run_physics

    physics = run_physics(scan_dir)
    phys_mask = sitk.GetArrayFromImage(physics["mask"]).astype(np.uint8)

    import ml.train as train_mod

    calls: list[str] = []

    def _boom(name):
        def _raise(*args, **kwargs):
            calls.append(name)
            raise AssertionError(f"{name} must not be called in off mode")
        return _raise

    orig = {
        "_load_checkpoint": infer._load_checkpoint,
        "score_candidates": infer.score_candidates,
        "grad_cam_heat": infer.grad_cam_heat,
        "candidate_centres": infer.candidate_centres,
        "build_model": train_mod.build_model,
    }
    infer._load_checkpoint = _boom("_load_checkpoint")
    infer.score_candidates = _boom("score_candidates")
    infer.grad_cam_heat = _boom("grad_cam_heat")
    infer.candidate_centres = _boom("candidate_centres")
    train_mod.build_model = _boom("build_model")
    try:
        findings, mask_path = analyze(scan_dir, ai="off", out_dir=out_dir)
    finally:
        infer._load_checkpoint = orig["_load_checkpoint"]
        infer.score_candidates = orig["score_candidates"]
        infer.grad_cam_heat = orig["grad_cam_heat"]
        infer.candidate_centres = orig["candidate_centres"]
        train_mod.build_model = orig["build_model"]

    assert calls == [], f"model was touched in off mode: {calls}"

    ai = findings["ai"]
    assert ai["status"] == "off"
    assert ai["score"] == 0.0
    assert ai["box"] is None

    mask_arr = sitk.GetArrayFromImage(sitk.ReadImage(mask_path))
    assert np.array_equal(mask_arr.astype(np.uint8), phys_mask)


def test_missing_checkpoint_falls_back_to_off(tmp_path):
    """Feature: forensics-ai, Property 9 (missing checkpoint): fall back to off.

    When ``best.pt`` is absent, ``analyze`` in ``experimental`` mode degrades to
    physics-only output (``status == "off"``, ``score == 0.0``, ``box is None``)
    without raising and without loading the model.

    Validates Requirements 3.5, 5.4.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")
    missing = str(tmp_path / "does" / "not" / "exist.pt")
    assert not os.path.exists(missing)

    import ml.train as train_mod

    calls: list[str] = []

    def _boom(name):
        def _raise(*args, **kwargs):
            calls.append(name)
            raise AssertionError(f"{name} must not be called with a missing checkpoint")
        return _raise

    orig_load = infer._load_checkpoint
    orig_build = train_mod.build_model
    infer._load_checkpoint = _boom("_load_checkpoint")
    train_mod.build_model = _boom("build_model")
    try:
        findings, _ = analyze(
            scan_dir, ai="experimental", out_dir=out_dir, ckpt_path=missing
        )
    finally:
        infer._load_checkpoint = orig_load
        train_mod.build_model = orig_build

    assert calls == []
    assert findings["ai"]["status"] == "off"
    assert findings["ai"]["score"] == 0.0
    assert findings["ai"]["box"] is None


def test_off_mode_never_imports_torch(tmp_path):
    """Feature: forensics-ai, Property 9 (lazy imports): off mode never imports torch/monai.

    A fresh interpreter imports ``ml.analyze`` (which must not import ``torch``
    or ``monai`` at module top level), runs ``analyze(..., ai="off")`` on a
    synthetic series, and asserts that neither ``torch`` nor ``monai`` ended up
    in ``sys.modules``. Running this in a subprocess is the only reliable way to
    assert "the model runtime was never imported", since the in-process test
    session imports ``torch`` for other tests.

    Validates Requirements 3.4, 5.4.
    """
    scan_dir = str(tmp_path / "scan")
    out_dir = str(tmp_path / "out")

    script = textwrap.dedent(
        f"""
        import sys
        from ml.tests.synth_dicom import phantom, write_series
        import ml.analyze as analyze_mod

        # Guard: ml.analyze must not drag in the deep-learning stack on import.
        assert "torch" not in sys.modules, "ml.analyze imported torch at module top level"
        assert "monai" not in sys.modules, "ml.analyze imported monai at module top level"

        hu = phantom(shape={SMALL_SHAPE!r}, seed=0)
        write_series(hu, {scan_dir!r})

        findings, mask_path = analyze_mod.analyze({scan_dir!r}, ai="off", out_dir={out_dir!r})

        assert findings["ai"]["status"] == "off", findings["ai"]
        assert findings["ai"]["score"] == 0.0
        assert findings["ai"]["box"] is None

        # The off path must never load the model runtime.
        assert "torch" not in sys.modules, "torch was imported in the off path"
        assert "monai" not in sys.modules, "monai was imported in the off path"
        print("OFF_PATH_MODEL_FREE_OK")
        """
    )

    repo_root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"subprocess failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "OFF_PATH_MODEL_FREE_OK" in result.stdout, result.stdout
