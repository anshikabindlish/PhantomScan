# Product

PhantomScan detects "ghost tumours": cancer that was added to or erased from a
CT scan after it leaves the scanner. Built for Kiroween 2026, Frankenstein
category.

## The problem

Once a CT scan leaves the scanner, its image data can be tampered with: a tumour
can be inserted into a healthy scan or erased from a cancerous one. PhantomScan
catches both.

## How it works

Two tracks cover sealed and unsigned scans.

- **Track 1 — Sealed scans.** Every slice is sealed when stored (SHA-256 hash +
  AWS KMS signature) and verified when opened. Any change to the pixel data
  breaks the signature.
- **Track 2 — Unsigned scans.** Scans without a seal get a physics check (CT
  noise characteristics and slice continuity) plus a 3D CNN with Grad-CAM that
  locates the edited region.

## Users

- Radiologists, who need to trust the image they are reading.
- Hospital security teams, who need to detect and investigate tampering.

## Demo

The demo uses public data only.
