# Forensics research notes (CT-GAN data)

Research demo. Not for clinical use. Done with Claude Code to inform the forensics-physics spec.

## Data

- CT-GAN tampered CT dataset (Mirsky et al. 2019, UCI #520, CC BY 4.0): 100 lung CT scans, 98 patients.
- Labels `type,uuid,slice,x,y`: FB = real cancer removed, FM = fake cancer injected (tampered);
  TM = real cancer (untouched); TB = untouched scan with no cancer. **TB rows are placeholders
  with x = y = slice = 0** (no location).
- Verified: `slice` = our k (slices sorted by ImagePositionPatient z, bottom to top), x = i, y = j.
  At FM locations the centre is ~+30 HU (nodule) vs ~-900 HU six slices away.
- Locations: 113 tampered (72 FB, 41 FM), 35 TM; 70 tampered scans, 30 clean.

## Patch set (ml/data/make_patches.py)

493 cubes of 80^3 HU: label 1 = FB/FM; label 0 = TM + random lung points (hard negatives so the
model can't just learn "nodule vs no nodule"). Split by patient: train 69 / val 14 / test 15 patients.

## Physics features measured on the patch set (16^3 centre window; AUC, direction noted)

Residual r = volume - 3x3x3 median filter.

| Feature | Tampered vs clean | FB vs random lung | FM vs real nodule (TM) |
|---|---|---|---|
| lag-1 in-plane autocorrelation of r (**lower = suspicious**) | 0.75 | 0.70 | **0.93** |
| mean abs slice-to-slice difference, centre vs cube (**lower = suspicious**) | 0.50 | 0.71 | 0.41 |
| median abs r, centre vs cube (lower = suspicious) | 0.44 | 0.38 | 0.73 |
| max z-jump in the centre column vs median (higher = suspicious) | 0.59 | 0.57 | 0.70 |

Reading: real CT noise is spatially correlated (reconstruction kernel); GAN-written voxels have
"whiter" noise, so the residual's autocorrelation drops. In-painted removals (FB) are also smoother
between slices. These are patch-level numbers centred on known edits; a whole-scan sliding-window
detector will score lower and must be evaluated separately.
