"""Acceptance tests on a synthetic DICOM series (task 6 of forensics-ai).

This is the required example/acceptance suite for Requirement 5. It runs the
``analyze`` orchestration in ``ml/analyze.py`` end-to-end on a *small*,
geometry-correct synthetic DICOM series written by the existing
``ml/tests/synth_dicom.py`` helper (``write_series`` + ``phantom``), and asserts:

- **Req 5.1** -- the suite builds a synthetic series via ``synth_dicom.py``. The
  helper shuffles filenames and reverses ``InstanceNumber``, so a passing run
  also confirms correct 0-based bottom-to-top z-sorting.
- **Req 5.2 / 3.1** -- the returned findings (and the written ``findings.json``)
  have *exactly* the ``api.md`` structure:
  ``{"physics": {"slice_scores", "suspicious_slices"}, "ai": {"status", "score", "box"}}``;
  ``ai.box`` is either an object ``{i0, j0, k0, i1, j1, k1}`` or ``null``, with
  no extra or missing keys at any level.
- **Req 5.3 / 3.6** -- the written ``mask.nrrd`` copies the Volume's exact size,
  spacing, origin and direction, is ``uint8``, and has values only in ``{0, 1}``.
- **Req 5.4 / 3.4** -- ``ai="off"`` never loads the model: the scoring/Grad-CAM
  seams are patched to raise if touched (in-process), and a fresh subprocess
  proves ``torch``/``monai`` never enter ``sys.modules`` on the off path (the
  authoritative "model runtime never imported" proof).
- **Req 4.1-4.3** -- the ``python -m ml.analyze`` CLI runs the analyzer and
  prints the findings as JSON, honours ``--ai``, and defaults to
  ``experimental``.

Index convention (design.md): arrays are ``(K, J, I)`` and every box/mask
coordinate is a voxel index ``(i, j, k)``, so array indexing is ``arr[k, j, i]``.

Task 4.2's ``ml/tests/test_analyze_props.py`` holds the Hypothesis property
suite for the same ``analyze`` surface; this file is the deterministic
example/acceptance suite and keeps the api.md-conformance, geometry and
off-path-model-free checks explicit here. The series stays small
(``phantom((40, 96, 96))``, NOT 300 slices) so the suite runs fast -- the 90s /
300-slice budget (Req 6.1) is a production target validated on real scans.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import textwrap
from contextlib import redirect_stdout

import numpy as np
import SimpleITK as sitk

import ml.analyze as analyze_mod
import ml.infer as infer
from ml.analyze import analyze, main
from ml.physics import run_physics
from ml.tests.synth_dicom import phantom, write_series

# A small phantom: a body ellipse with two lungs, small enough that building the
# series and running physics is quick, large enough to exercise geometry and the
# api.md contract. Deliberately NOT 300 slices.
SHAPE = (40, 96, 96)  # (K, J, I)

# The exact api.md contract.
TOP_KEYS = {"physics", "ai"}
PHYSICS_KEYS = {"slice_scores", "suspicious_slices"}
AI_KEYS = {"status", "score", "box"}
BOX_KEYS = {"i0", "j0", "k0", "i1", "j1", "k1"}


def _write_scan(out_dir: str, shape=SHAPE, seed: int = 0) -> str:
    """Write a small synthetic DICOM series and return the series directory."""
    hu = phantom(shape=shape, seed=seed)
    return write_series(hu, out_dir)


def _geometry(image: sitk.Image):
    """Return (size, spacing, origin, direction) as a comparable tuple."""
    return (
        tuple(image.GetSize()),
        tuple(image.GetSpacing()),
        tuple(image.GetOrigin()),
        tuple(image.GetDirection()),
    )


def _assert_api_contract(findings: dict) -> None:
    """Assert ``findings`` matches .kiro/steering/api.md exactly (Req 5.2, 3.1).

    No extra or missing keys at any level; value types and the box object/null
    shape all follow the contract.
    """
    # Top level: exactly {"physics", "ai"}.
    assert set(findings) == TOP_KEYS, f"top-level keys: {sorted(findings)}"

    # physics: exactly {"slice_scores", "suspicious_slices"}.
    physics = findings["physics"]
    assert set(physics) == PHYSICS_KEYS, f"physics keys: {sorted(physics)}"
    assert isinstance(physics["slice_scores"], list)
    assert all(isinstance(s, float) for s in physics["slice_scores"])
    assert isinstance(physics["suspicious_slices"], list)
    assert all(isinstance(s, int) for s in physics["suspicious_slices"])

    # ai: exactly {"status", "score", "box"}.
    ai = findings["ai"]
    assert set(ai) == AI_KEYS, f"ai keys: {sorted(ai)}"
    assert ai["status"] in {"ok", "experimental", "off"}
    assert isinstance(ai["score"], float)
    assert 0.0 <= ai["score"] <= 1.0

    # box: an object with exactly the six int keys, or null. No extra/missing.
    box = ai["box"]
    assert box is None or isinstance(box, dict)
    if isinstance(box, dict):
        assert set(box) == BOX_KEYS, f"box keys: {sorted(box)}"
        for key in BOX_KEYS:
            assert isinstance(box[key], int), (key, type(box[key]))
        # Half-open box: inclusive min <= exclusive max on each axis.
        assert box["i0"] <= box["i1"]
        assert box["j0"] <= box["j1"]
        assert box["k0"] <= box["k1"]


# ---------------------------------------------------------------------------
# Req 5.1, 5.2, 3.1 -- synthetic series + api.md JSON contract (+ persistence)
# ---------------------------------------------------------------------------

def test_findings_match_api_contract_and_findings_json(tmp_path):
    """Req 5.1, 5.2, 3.1: synthetic series -> findings match api.md exactly.

    Builds the synthetic DICOM series, runs ``analyze(..., ai="off")`` (the
    model-free path keeps the acceptance run fast), and asserts the returned
    findings match the api.md structure with no extra/missing keys at any level.
    Also confirms ``mask_path`` exists and that ``findings.json`` is written
    beside it and equals the returned findings.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    findings, mask_path = analyze(scan_dir, ai="off", out_dir=out_dir)

    # api.md contract, exact keys at every level.
    _assert_api_contract(findings)

    # slice_scores has one entry per slice (K); suspicious_slices are ascending.
    volume_image = run_physics(scan_dir)["mask"]
    k = volume_image.GetSize()[2]
    assert len(findings["physics"]["slice_scores"]) == k
    susp = findings["physics"]["suspicious_slices"]
    assert susp == sorted(susp)
    assert all(0 <= s < k for s in susp)

    # mask_path is a real file.
    assert isinstance(mask_path, str)
    assert os.path.exists(mask_path)

    # findings.json is written beside mask.nrrd and equals the return value.
    findings_path = os.path.join(os.path.dirname(mask_path), "findings.json")
    assert os.path.exists(findings_path)
    with open(findings_path, encoding="utf-8") as fh:
        on_disk = json.load(fh)
    _assert_api_contract(on_disk)
    assert on_disk == findings


def test_box_is_null_in_off_mode(tmp_path):
    """Req 3.4: in off mode ``ai.box`` is null, ``status`` off, ``score`` 0.0."""
    scan_dir = _write_scan(str(tmp_path / "scan"))
    findings, _ = analyze(scan_dir, ai="off", out_dir=str(tmp_path / "out"))
    assert findings["ai"]["box"] is None
    assert findings["ai"]["status"] == "off"
    assert findings["ai"]["score"] == 0.0


# ---------------------------------------------------------------------------
# Req 5.3, 3.6 -- the written mask.nrrd copies Volume geometry exactly
# ---------------------------------------------------------------------------

def test_mask_nrrd_geometry_matches_volume(tmp_path):
    """Req 5.3, 3.6: mask.nrrd size/spacing/origin/direction == Volume's.

    Loads the written ``mask.nrrd`` and asserts its geometry equals the Volume
    image's (the physics ``mask`` image, which carries the Volume geometry), its
    dtype is ``uint8``, and its values are only ``{0, 1}``.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    _, mask_path = analyze(scan_dir, ai="off", out_dir=out_dir)

    volume_image = run_physics(scan_dir)["mask"]
    mask_img = sitk.ReadImage(mask_path)

    # Exact geometry copy on all four fields.
    assert mask_img.GetSize() == volume_image.GetSize()
    assert mask_img.GetSpacing() == volume_image.GetSpacing()
    assert mask_img.GetOrigin() == volume_image.GetOrigin()
    assert mask_img.GetDirection() == volume_image.GetDirection()
    assert _geometry(mask_img) == _geometry(volume_image)

    # uint8, values in {0, 1}.
    mask_arr = sitk.GetArrayFromImage(mask_img)
    assert mask_arr.dtype == np.uint8
    assert set(np.unique(mask_arr).tolist()) <= {0, 1}

    # Off mode => the mask equals the physics mask exactly (heat all-zero).
    phys_mask = sitk.GetArrayFromImage(volume_image).astype(np.uint8)
    assert np.array_equal(mask_arr, phys_mask)


# ---------------------------------------------------------------------------
# Req 5.4, 3.4 -- ai="off" never loads the model
# ---------------------------------------------------------------------------

def test_off_mode_never_loads_model_inprocess(tmp_path):
    """Req 5.4, 3.4: ai="off" never touches the checkpoint/model builder.

    Patches ``torch.load``, ``ml.train.build_model`` and the ``ml.infer`` seams
    (``_load_checkpoint``, ``score_candidates``, ``grad_cam_heat``,
    ``candidate_centres``) to raise if invoked, then asserts ``analyze(...,
    ai="off")`` succeeds with ``status == "off"``, ``score == 0.0`` and
    ``box is None`` without any of them firing.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    import torch
    import ml.train as train_mod

    calls: list[str] = []

    def _boom(name):
        def _raise(*args, **kwargs):
            calls.append(name)
            raise AssertionError(f"{name} must not be called in off mode")
        return _raise

    orig = {
        ("torch", "load"): torch.load,
        ("train", "build_model"): train_mod.build_model,
        ("infer", "_load_checkpoint"): infer._load_checkpoint,
        ("infer", "score_candidates"): infer.score_candidates,
        ("infer", "grad_cam_heat"): infer.grad_cam_heat,
        ("infer", "candidate_centres"): infer.candidate_centres,
    }
    torch.load = _boom("torch.load")
    train_mod.build_model = _boom("build_model")
    infer._load_checkpoint = _boom("_load_checkpoint")
    infer.score_candidates = _boom("score_candidates")
    infer.grad_cam_heat = _boom("grad_cam_heat")
    infer.candidate_centres = _boom("candidate_centres")
    try:
        findings, mask_path = analyze(scan_dir, ai="off", out_dir=out_dir)
    finally:
        torch.load = orig[("torch", "load")]
        train_mod.build_model = orig[("train", "build_model")]
        infer._load_checkpoint = orig[("infer", "_load_checkpoint")]
        infer.score_candidates = orig[("infer", "score_candidates")]
        infer.grad_cam_heat = orig[("infer", "grad_cam_heat")]
        infer.candidate_centres = orig[("infer", "candidate_centres")]

    assert calls == [], f"model runtime was touched in off mode: {calls}"
    assert findings["ai"]["status"] == "off"
    assert findings["ai"]["score"] == 0.0
    assert findings["ai"]["box"] is None
    assert os.path.exists(mask_path)


def test_off_mode_never_imports_torch_or_monai_subprocess(tmp_path):
    """Req 5.4, 3.4: fresh interpreter -- off path keeps torch/monai out of sys.modules.

    This subprocess check is the authoritative proof that the off path never
    loads the model runtime: an in-process assertion cannot prove it because the
    pytest session imports ``torch`` for other tests. A clean interpreter imports
    ``ml.analyze`` (which must not pull in the deep-learning stack at module top
    level), runs ``analyze(..., ai="off")`` on a synthetic series, and asserts
    neither ``torch`` nor ``monai`` ever entered ``sys.modules``.
    """
    scan_dir = str(tmp_path / "scan")
    out_dir = str(tmp_path / "out")

    script = textwrap.dedent(
        f"""
        import sys
        from ml.tests.synth_dicom import phantom, write_series
        import ml.analyze as analyze_mod

        # Importing ml.analyze must not drag in the deep-learning stack.
        assert "torch" not in sys.modules, "ml.analyze imported torch at import time"
        assert "monai" not in sys.modules, "ml.analyze imported monai at import time"

        write_series(phantom(shape={SHAPE!r}, seed=0), {scan_dir!r})
        findings, mask_path = analyze_mod.analyze(
            {scan_dir!r}, ai="off", out_dir={out_dir!r}
        )

        assert findings["ai"]["status"] == "off", findings["ai"]
        assert findings["ai"]["score"] == 0.0
        assert findings["ai"]["box"] is None

        # The off path must never load the model runtime.
        assert "torch" not in sys.modules, "torch was imported on the off path"
        assert "monai" not in sys.modules, "monai was imported on the off path"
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


# ---------------------------------------------------------------------------
# Req 4.1, 4.2, 4.3 -- the python -m ml.analyze CLI
# ---------------------------------------------------------------------------

def test_cli_runs_and_prints_json(tmp_path):
    """Req 4.1, 4.2: ``main([scan_dir, --ai off])`` prints api.md JSON to stdout.

    The CLI runs the analyzer and prints the findings dict as JSON. ``--ai off``
    keeps the run model-free and fast while still exercising the full CLI path.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))
    out_dir = str(tmp_path / "out")

    buf = io.StringIO()
    with redirect_stdout(buf):
        main([scan_dir, "--ai", "off", "--out", out_dir])

    parsed = json.loads(buf.getvalue())
    _assert_api_contract(parsed)
    assert parsed["ai"]["status"] == "off"


def test_cli_ai_mode_passthrough_and_default(tmp_path, monkeypatch):
    """Req 4.2, 4.3: ``--ai`` is passed through; omitting it defaults to experimental.

    ``analyze`` is replaced with a recorder so the CLI's argument wiring is
    checked without loading the model: supplying ``--ai off`` forwards ``"off"``,
    and omitting ``--ai`` forwards the default ``"experimental"``.
    """
    scan_dir = _write_scan(str(tmp_path / "scan"))

    recorded: list[dict] = []

    def _fake_analyze(scan_dir_arg, ai="experimental", out_dir="ml/out", **kwargs):
        recorded.append({"scan_dir": scan_dir_arg, "ai": ai, "out_dir": out_dir})
        return ({"physics": {"slice_scores": [], "suspicious_slices": []},
                 "ai": {"status": ai, "score": 0.0, "box": None}}, "mask.nrrd")

    monkeypatch.setattr(analyze_mod, "analyze", _fake_analyze)

    # Explicit --ai off is forwarded.
    buf = io.StringIO()
    with redirect_stdout(buf):
        main([scan_dir, "--ai", "off"])
    assert recorded[-1]["ai"] == "off"
    assert recorded[-1]["scan_dir"] == scan_dir

    # Omitting --ai defaults to experimental (Req 4.3).
    with redirect_stdout(io.StringIO()):
        main([scan_dir])
    assert recorded[-1]["ai"] == "experimental"
