# PhantomScan forensics: model card

**Research demo. Not for clinical use.**

## What it does

Given a lung CT series, PhantomScan's forensics module flags regions that may have been edited
(a tumour injected or removed). It has two parts:

| Part | Method | Status in the demo |
|---|---|---|
| Physics check (`ml/physics.py`) | Scanner-noise residual (volume minus 3x3x3 median): lag-1 autocorrelation, slice-to-slice continuity and jumps, scored against the scan's own lung windows | On: points to candidate regions |
| AI check (`ml/infer.py`, `ml/analyze.py`) | MONAI 3D ResNet10 on 64^3 HU patches, Grad-CAM on `layer4` for the box/heat map | **Experimental** |

The definitive tamper check for scans sealed at the scanner is the cryptographic seal (backend);
the forensics module is supporting evidence for unsealed scans.

## Data

- CT-GAN tampered CT dataset: Mirsky et al., "CT-GAN: Malicious Tampering of 3D Medical Imagery
  using Deep Learning", USENIX Security 2019. UCI ML Repository #520, CC BY 4.0.
- 100 lung CT scans from 98 patients (public research data, no patient identifiers used).
- Labels: FB = real cancer removed, FM = fake cancer injected (tampered); TM = real cancer;
  TB = untouched scan. 113 tampered locations, 35 real-cancer locations.

## AI model evaluation (held-out patients)

Split by patient: train 69 / val 14 / test 15 patients. Test set: 85 patches, 22 tampered
(17 removed, 5 injected), 63 clean (6 real nodules, 57 random lung).

| Metric (test) | Value |
|---|---|
| ROC AUC | 0.70 |
| Accuracy @ 0.5 | 0.75, but recall only 0.18 (4 of 22 tampered) |
| Recall / false-positive rate @ 0.4 | 0.50 / 0.29 |

Full numbers: `ml/models/EVAL.md`, `ml/models/metrics.json`.

## Physics check evaluation

- Patch level (493 labelled patches): noise-residual autocorrelation separates fake vs real nodules
  with AUC 0.93, and tampered vs clean with AUC 0.75 (`ml/RESEARCH.md`).
- Whole scan (6 real scans): edited regions rank in the top 0.3-20% of lung windows; real,
  untouched nodules also rank in the top 9-21%. So the physics check highlights candidates; it does
  not prove tampering on its own.

## Limitations

- Small dataset (100 scans, one attack method). Not tested on other scanners, protocols or attacks.
- The AI model is weak (AUC 0.70, low recall) and is shown as "experimental".
- Real nodules can look suspicious to both checks.
- No clinical validation of any kind. Never use for diagnosis or treatment decisions.
