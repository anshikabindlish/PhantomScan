"""Orchestration for the PhantomScan forensics AI stage.

``analyze(scan_dir, ...)`` runs the physics stage, optionally confirms the
suspicious regions with the trained MONAI classifier plus a Grad-CAM heat map,
merges the heat with the physics mask, and writes a geometry-aligned
``mask.nrrd`` together with a ``findings.json`` that conforms exactly to
``.kiro/steering/api.md``.

Only light modules are imported at top level. ``torch`` and ``monai`` are never
imported here; the AI branch calls into ``ml.infer``, which imports the
deep-learning stack lazily only when scoring actually runs. The ``ai="off"``
path and the missing-checkpoint path therefore never touch the model runtime
(Requirements 3.4, 3.5).

Index convention: slices are 0-based and sorted bottom-to-top by
ImagePositionPatient z (as ``ml.data.load.load_series`` guarantees); arrays are
``(K, J, I)`` and every box/mask coordinate is a voxel index ``(i, j, k)``.
"""

from __future__ import annotations

import json
import os

import numpy as np
import SimpleITK as sitk

from ml import infer, noise_clf
from ml.data.load import load_series, save_nrrd
from ml.physics import run_physics

# Default AI model: the noise-feature classifier (test AUC 0.874, see ml/MODEL_CARD.md).
# A path ending in ".npz" selects it; any other existing path (e.g. ml/models/best.pt)
# selects the older MONAI CNN + Grad-CAM branch (test AUC 0.70).
CKPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "noise_clf_train.npz")
NOISE_HALF = (6, 12, 12)  # heat/box half-size around a flagged candidate, voxels (k, j, i)


def _noise_branch(vol_hu, physics, spacing, shape):
    """Score lump + physics-peak candidates with the noise classifier.

    Returns (score, box, heat). heat holds each flagged candidate's probability in a
    small box around it (max-merged); box surrounds the top candidate when >= 0.5.
    """
    lungs = sitk.GetArrayFromImage(physics["lungs"]).astype(bool)
    pts = noise_clf.lump_candidates(vol_hu, spacing, lungs)                # (k, j, i)
    pts += [(k, j, i) for (i, j, k) in infer.candidate_centres(physics)]  # physics peaks
    kept = []
    for p in pts:  # drop near-duplicates (within 12 voxels)
        if all(max(abs(p[0] - q[0]), abs(p[1] - q[1]), abs(p[2] - q[2])) >= 12 for q in kept):
            kept.append(p)
    probs = noise_clf.score_points(vol_hu, kept)
    heat = np.zeros(shape, dtype=np.float32)
    if len(probs) == 0:
        return 0.0, None, heat

    def _bounds(c):
        lo = [max(c[a] - NOISE_HALF[a], 0) for a in range(3)]
        hi = [min(c[a] + NOISE_HALF[a], shape[a] - 1) for a in range(3)]
        return lo, hi

    for c, pr in zip(kept, probs):
        if pr >= infer.HEAT_THRESH:
            lo, hi = _bounds(c)
            region = heat[lo[0]:hi[0] + 1, lo[1]:hi[1] + 1, lo[2]:hi[2] + 1]
            np.maximum(region, pr, out=region)
    top = int(np.argmax(probs))
    score = float(probs[top])
    box = None
    if score >= infer.HEAT_THRESH:
        lo, hi = _bounds(kept[top])
        box = {"i0": int(lo[2]), "j0": int(lo[1]), "k0": int(lo[0]),
               "i1": int(hi[2]), "j1": int(hi[1]), "k1": int(hi[0])}
    return score, box, heat


def _write_json(path: str, obj: dict) -> None:
    """Write ``obj`` as pretty JSON, creating the parent directory if needed."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)


def analyze(
    scan_dir: str,
    ai: str = "experimental",
    out_dir: str = "ml/out",
    ckpt_path: str = CKPT_PATH,
) -> tuple[dict, str]:
    """Run the full forensics pipeline and return ``(findings, mask_path)``.

    The physics stage is always run; its result is both the geometry source of
    truth (via the ``mask`` image) and the source of ``slice_scores`` /
    ``suspicious_slices`` in the findings (Requirements 3.1, 3.2).

    The AI stage runs only when ``ai`` is ``"experimental"`` or ``"ok"`` **and**
    the checkpoint at ``ckpt_path`` exists. In that case candidates are drawn
    from the physics result, scored by the model, and a Grad-CAM heat map is
    built for the confirmed candidates; ``ai.score`` is the maximum candidate
    probability and ``ai.box`` is the bounding box around the top candidate when
    at least one probability reaches ``0.5`` (Requirements 2.3-2.5). The AI
    status is ``"experimental"`` because the shipped checkpoint scores test AUC
    0.70 (Requirements 0.2, 3.4, 3.5).

    When ``ai == "off"`` or the checkpoint is missing, the AI branch is skipped
    entirely: no candidate generation, no ``torch``/``monai`` import, the heat
    map stays all-zero, ``status`` is ``"off"``, ``score`` is ``0.0`` and
    ``box`` is ``None`` (Requirements 3.4, 3.5).

    The output mask is ``physics_mask OR (heat >= 0.5)`` cast to uint8, written
    as ``<out_dir>/<scan_id>/mask.nrrd`` with the Volume's exact size, spacing,
    origin and direction (copied via ``CopyInformation``); ``findings.json`` is
    written beside it (Requirements 3.3, 3.6, 3.7).
    """
    physics = run_physics(scan_dir)

    # The physics ``mask`` image carries the Volume geometry exactly (it was
    # built by CopyInformation from the same load_series image), so it is the
    # single geometry source of truth and avoids a second DICOM read.
    volume_image = physics["mask"]
    phys_mask = sitk.GetArrayFromImage(physics["mask"]).astype(bool)

    use_ai = ai in ("experimental", "ok") and os.path.exists(ckpt_path)
    # The AI must see the CT in Hounsfield units, not the 0/1 physics mask.
    vol_hu = (
        sitk.GetArrayFromImage(load_series(scan_dir)).astype(np.float32)
        if use_ai else None
    )  # (K, J, I)

    if not use_ai:
        # Off mode or missing checkpoint: physics-only, model never loaded.
        status = "off"
        score = 0.0
        box = None
        heat = np.zeros(phys_mask.shape, dtype=np.float32)
    elif str(ckpt_path).endswith(".npz"):
        # Noise-feature classifier (default). No torch/monai needed.
        score, box, heat = _noise_branch(vol_hu, physics, volume_image.GetSpacing(), phys_mask.shape)
        status = ai                                        # "experimental" or "ok", as requested
    else:
        ckpt = infer._load_checkpoint(ckpt_path)          # lazy torch import here
        centres = infer.candidate_centres(physics)
        probs = infer.score_candidates(vol_hu, centres, ckpt)
        heat = infer.grad_cam_heat(vol_hu, centres, probs, ckpt)
        score = max(probs) if probs else 0.0
        status = "experimental"                            # checkpoint present
        if probs and max(probs) >= infer.HEAT_THRESH:
            top = centres[int(np.argmax(probs))]
            box = infer.heat_box(heat, top)
        else:
            box = None

    # Output mask = physics mask OR AI heat >= 0.5 (Req 3.3), uint8 1 = suspicious.
    mask_arr = (phys_mask | (heat >= infer.HEAT_THRESH)).astype(np.uint8)
    mask_img = sitk.GetImageFromArray(mask_arr)
    mask_img.CopyInformation(volume_image)                 # exact geometry copy

    scan_id = os.path.basename(os.path.normpath(scan_dir))
    dest = os.path.join(out_dir, scan_id)
    mask_path = os.path.join(dest, "mask.nrrd")
    save_nrrd(mask_img, mask_path)

    findings = {
        "physics": {
            "slice_scores": physics["slice_scores"],
            "suspicious_slices": physics["suspicious_slices"],
        },
        "ai": {"status": status, "score": float(score), "box": box},
    }
    _write_json(os.path.join(dest, "findings.json"), findings)

    return findings, mask_path


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point for ``python -m ml.analyze`` (Requirement 4).

    Parses a positional ``scan_dir``, an optional ``--ai`` mode
    (``off``/``experimental``/``ok``, default ``experimental``), and an optional
    ``--out`` output directory (default ``ml/out``), runs :func:`analyze`, and
    prints the findings dict as indented JSON to standard output.
    """
    import argparse

    ap = argparse.ArgumentParser(prog="ml.analyze")
    ap.add_argument("scan_dir", help="path to the DICOM series directory")
    ap.add_argument(
        "--ai",
        choices=["off", "experimental", "ok"],
        default="experimental",
        help="AI mode (default: experimental)",
    )
    ap.add_argument(
        "--out",
        default="ml/out",
        help="output directory (default: ml/out)",
    )
    args = ap.parse_args(argv)

    findings, _ = analyze(args.scan_dir, ai=args.ai, out_dir=args.out)
    print(json.dumps(findings, indent=2))


if __name__ == "__main__":
    main()
