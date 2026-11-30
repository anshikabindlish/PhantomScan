"""Train the 3D patch classifier (tampered vs clean) on patches.npz from ml/data/make_patches.py.

Runs on a GPU in Colab/Kaggle, or on CPU for a smoke test (--epochs 1 --limit 16).
Saves <out>/best.pt and <out>/metrics.json (accuracy, AUC, confusion matrix on the held-out
TEST patients, plus split sizes), as required by .kiro/steering/medical-safety.md.

    python -m ml.train --patches data/patches/patches.npz --out ml/models
"""
from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np
import torch
from monai.networks.nets import resnet10, resnet18
from torch.utils.data import DataLoader, Dataset

CROP = 64
HU_MIN, HU_MAX = -1000.0, 400.0  # lung window


def normalise(hu: np.ndarray) -> np.ndarray:
    return ((np.clip(hu.astype(np.float32), HU_MIN, HU_MAX) - HU_MIN) / (HU_MAX - HU_MIN)).astype(np.float32)


def center_crop(cube: np.ndarray, size: int = CROP) -> np.ndarray:
    o = [(s - size) // 2 for s in cube.shape]
    return cube[o[0]:o[0] + size, o[1]:o[1] + size, o[2]:o[2] + size]


class PatchSet(Dataset):
    def __init__(self, cubes: np.ndarray, labels: np.ndarray, augment: bool, seed: int = 0):
        self.cubes, self.labels, self.augment = cubes, labels, augment
        self.rng = np.random.default_rng(seed)

    def __len__(self):
        return len(self.labels)

    def __getitem__(self, idx):
        cube = self.cubes[idx]
        if self.augment:
            # random shift inside the stored cube, flips, and 90-degree turns in the axial plane
            o = [int(self.rng.integers(0, s - CROP + 1)) for s in cube.shape]
            cube = cube[o[0]:o[0] + CROP, o[1]:o[1] + CROP, o[2]:o[2] + CROP]
            for ax in (0, 1, 2):
                if self.rng.random() < 0.5:
                    cube = np.flip(cube, axis=ax)
            cube = np.rot90(cube, k=int(self.rng.integers(0, 4)), axes=(1, 2))
        else:
            cube = center_crop(cube)
        x = normalise(np.ascontiguousarray(cube))[None]  # (1, 64, 64, 64)
        return torch.from_numpy(x), torch.tensor(int(self.labels[idx]))


def build_model(arch: str = "resnet10") -> torch.nn.Module:
    net = {"resnet10": resnet10, "resnet18": resnet18}[arch]
    return net(spatial_dims=3, n_input_channels=1, num_classes=2)


def auc_score(y: np.ndarray, p: np.ndarray) -> float:
    """Rank-based ROC AUC (no sklearn dependency). Returns nan if one class is missing."""
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    ranks = np.argsort(np.argsort(np.concatenate([pos, neg]))) + 1
    return float((ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


@torch.no_grad()
def evaluate(model, loader, device):
    model.eval()
    ys, ps = [], []
    for x, y in loader:
        p = torch.softmax(model(x.to(device)), dim=1)[:, 1].cpu().numpy()
        ys.append(y.numpy()), ps.append(p)
    y, p = np.concatenate(ys), np.concatenate(ps)
    pred = (p >= 0.5).astype(int)
    cm = [[int(((y == a) & (pred == b)).sum()) for b in (0, 1)] for a in (0, 1)]
    return {"accuracy": float((pred == y).mean()), "auc": auc_score(y, p),
            "confusion_matrix": cm, "n": int(len(y)), "n_tampered": int(y.sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--patches", default="data/patches/patches.npz")
    ap.add_argument("--out", default="ml/models")
    ap.add_argument("--arch", default="resnet10", choices=["resnet10", "resnet18"])
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--patience", type=int, default=10)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--limit", type=int, default=0, help="smoke test: use only N patches per split")
    args = ap.parse_args()

    torch.manual_seed(0)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    d = np.load(args.patches, allow_pickle=False)
    cubes, labels, split = d["cubes"], d["labels"], d["split"].astype(str)

    def subset(name):
        idx = np.where(split == name)[0]
        return idx[: args.limit] if args.limit else idx

    idx = {s: subset(s) for s in ("train", "val", "test")}
    print({s: (len(i), int(labels[i].sum())) for s, i in idx.items()}, "device", device)
    loaders = {
        s: DataLoader(PatchSet(cubes[i], labels[i], augment=(s == "train")), batch_size=args.batch,
                      shuffle=(s == "train"), num_workers=2 if device == "cuda" else 0)
        for s, i in idx.items()
    }

    model = build_model(args.arch).to(device)
    pos = max(1, int(labels[idx["train"]].sum()))
    neg = max(1, len(idx["train"]) - pos)
    loss_fn = torch.nn.CrossEntropyLoss(weight=torch.tensor([1.0, neg / pos], device=device))
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    os.makedirs(args.out, exist_ok=True)
    best, best_epoch, history = -1.0, -1, []

    for epoch in range(args.epochs):
        model.train()
        t0, total = time.time(), 0.0
        for x, y in loaders["train"]:
            opt.zero_grad()
            loss = loss_fn(model(x.to(device)), y.to(device))
            loss.backward()
            opt.step()
            total += loss.item() * len(y)
        val = evaluate(model, loaders["val"], device)
        score = val["auc"] if not np.isnan(val["auc"]) else val["accuracy"]
        history.append({"epoch": epoch, "loss": total / max(1, len(idx["train"])), **val})
        print(f"epoch {epoch:3d} loss {history[-1]['loss']:.4f} val_auc {val['auc']:.3f} "
              f"val_acc {val['accuracy']:.3f} ({time.time() - t0:.0f}s)")
        if score > best:
            best, best_epoch = score, epoch
            torch.save({"arch": args.arch, "state_dict": model.state_dict(), "crop": CROP,
                        "hu_window": [HU_MIN, HU_MAX]}, os.path.join(args.out, "best.pt"))
        elif epoch - best_epoch >= args.patience:
            print("early stopping")
            break

    ckpt = torch.load(os.path.join(args.out, "best.pt"), map_location=device)
    model.load_state_dict(ckpt["state_dict"])
    metrics = {
        "test_set": "held-out patients (split by patient, see data/patches/split.csv)",
        "test": evaluate(model, loaders["test"], device),
        "val_best": best, "best_epoch": best_epoch, "arch": args.arch,
        "split_sizes": {s: {"patches": len(i), "tampered": int(labels[i].sum())} for s, i in idx.items()},
        "history": history,
    }
    with open(os.path.join(args.out, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    print("TEST", json.dumps(metrics["test"]))


if __name__ == "__main__":
    main()
