"""Build the integrity ``report`` string from payload fields only.

Per the medical-safety steering rules, the text states only what ``status``,
``seal``, ``physics``, and ``ai`` contain: no diagnosis, no treatment advice, no
finding absent from the payload, no clinical-accuracy claim. It always ends with
the exact notice. Both FixtureSource and (Phase 2) LiveSource build their report
through this one function.
"""

from __future__ import annotations

from app.schemas import IntegrityData

NOTICE = "Research demo. Not for clinical use."


def _format_slices(slices: list[int]) -> str:
    """Render a list of 0-based slice indices as a readable run, e.g. "41-44"."""
    if not slices:
        return ""
    ordered = sorted(slices)
    # Collapse a single contiguous run into "a-b"; otherwise list them.
    if ordered == list(range(ordered[0], ordered[-1] + 1)) and len(ordered) > 1:
        return f"{ordered[0]}-{ordered[-1]}"
    return ", ".join(str(s) for s in ordered)


def build_report(data: IntegrityData) -> str:
    """Compose the ``report`` string for one integrity payload."""
    lines: list[str] = []

    # Seal (Track 1).
    if data.status == "signed_ok":
        lines.append(
            f"Seal verified: all {data.seal.checked_slices} checked slices "
            "match their signatures."
        )
    elif data.status == "signed_tampered":
        where = _format_slices(data.seal.tampered_slices)
        noun = "slice" if len(data.seal.tampered_slices) == 1 else "slices"
        verb = "its" if len(data.seal.tampered_slices) == 1 else "their"
        lines.append(
            f"Seal broken on {noun} {where}: {verb} pixel data no longer matches "
            f"the stored signature ({data.seal.checked_slices} slices checked)."
        )
    else:  # unsigned
        lines.append(
            "No seal on this scan; signature verification was not possible."
        )

    # Physics (Track 2).
    if data.physics.suspicious_slices:
        where = _format_slices(data.physics.suspicious_slices)
        noun = "slice" if len(data.physics.suspicious_slices) == 1 else "slices"
        lines.append(f"Physics check flagged {noun} {where} as suspicious.")
    elif data.status != "unsigned" and not any(data.physics.slice_scores):
        # Live mode skips physics on sealed scans: the seal covers every slice.
        lines.append("Physics check was not run: the seal covers this scan.")
    else:
        lines.append("Physics check found no suspicious slices.")

    # AI (Track 2).
    if data.ai.status == "off":
        lines.append("AI localization is off for this scan.")
    elif data.ai.box is None:
        lines.append(
            f"AI ({data.ai.status}) localized no region "
            f"(score {data.ai.score:.2f})."
        )
    else:
        b = data.ai.box
        lines.append(
            f"AI ({data.ai.status}) localized a suspicious region at voxel box "
            f"i[{b.i0}-{b.i1}] j[{b.j0}-{b.j1}] k[{b.k0}-{b.k1}] "
            f"(score {data.ai.score:.2f})."
        )

    lines.append(NOTICE)
    return " ".join(lines)
