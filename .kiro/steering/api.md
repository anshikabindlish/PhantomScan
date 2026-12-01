# API contract (every part of the app must follow this)

GET /scans

  -> [{ "id": str, "name": str, "status": "signed_ok" | "signed_tampered" | "unsigned", "slices": int }]

GET /scans/{id}/integrity

  -> {

       "scan_id": str,

       "status": "signed_ok" | "signed_tampered" | "unsigned",

       "seal":    { "checked_slices": int, "tampered_slices": [int] },

       "physics": { "slice_scores": [float], "suspicious_slices": [int] },

       "ai":      { "status": "ok" | "experimental" | "off",

                    "score": float,

                    "box": { "i0": int, "j0": int, "k0": int, "i1": int, "j1": int, "k1": int } | null },

       "mask_url": str | null,

       "report": str

     }

GET /scans/{id}/volume.nrrd    -> the CT volume in Hounsfield units (int16)

GET /scans/{id}/mask.nrrd      -> uint8 mask, 1 = suspicious voxel, same size/spacing/origin/direction as the volume

Rules:

- Slice index k is 0-based, slices sorted by ImagePositionPatient z (bottom to top). Every part of the app uses this same order.

- Box and mask use voxel indices (i, j, k) of the volume array.

- Python function in ml/: analyze(scan_dir: str) -> (findings: dict, mask_path: str); findings has the "physics" and "ai" keys above.

- Test fixtures for the viewer: ml/fixtures/test_volume.nrrd and ml/fixtures/test_mask.nrrd.
