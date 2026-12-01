# Patch model evaluation (held-out test patients)

Research demo. Not for clinical use.

- Model: MONAI ResNet10 (3D, 1 channel, 2 classes), 64^3 HU patches, lung window [-1000, 400].
- Trained on CPU (22 epochs, early stopping on val AUC; best epoch 14, val AUC 0.76).
- Data: CT-GAN (Mirsky et al. 2019), split by patient: train 69 / val 14 / test 15 patients.
- Test set: 85 patches from 15 held-out patients, 22 tampered (17 removed, 5 injected), 63 clean (6 real nodules, 57 random lung).

| Metric (test) | Value |
|---|---|
| ROC AUC | 0.70 |
| Accuracy @ 0.5 | 0.75 (confusion [[60, 3], [18, 4]]) |
| Recall @ 0.5 / 0.4 / 0.35 | 0.18 / 0.50 / 0.77 |
| False-positive rate @ 0.5 / 0.4 / 0.35 | 0.05 / 0.29 / 0.46 |

Mean predicted probability: injected 0.55, removed 0.41, real nodule 0.40, random lung 0.34.

**Decision: ai.status = "experimental".** The scores separate classes only weakly, and the test set is tiny
(5 injected patches). The physics check is the primary detector for the demo.
best.pt is not in git (57 MB): share it via Drive.
