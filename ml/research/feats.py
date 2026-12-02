"""Research (Claude Code): handcrafted noise/texture features per 80^3 patch -> classifier, patient-split."""
import numpy as np
from scipy import ndimage, stats
d = np.load('data/patches/patches_res.npz')
cubes, res, y, split, kinds = d['cubes'], d['res'], d['labels'], d['split'].astype(str), d['kinds'].astype(str)
def f_one(c, r):
    c = c.astype(np.float32); r = r.astype(np.float32) * 50.0
    out = []
    for h in (6, 10, 16):                         # centre windows of different sizes
        sl = (slice(40 - h, 40 + h),) * 3
        rc, cc = r[sl], c[sl]
        a, b = rc[:, :, 1:].ravel(), rc[:, :, :-1].ravel()
        a2, b2 = rc[:, 1:, :].ravel(), rc[:, :-1, :].ravel()
        a3, b3 = rc[1:].ravel(), rc[:-1].ravel()
        ac = lambda u, v: float(np.corrcoef(u, v)[0, 1]) if u.std() > 0 and v.std() > 0 else 0.0
        ring = np.abs(r[12:68, 12:68, 12:68]).mean() + 1e-3
        out += [ac(a, b), ac(a2, b2), ac(a3, b3), np.median(np.abs(rc)), np.abs(rc).mean() / ring,
                float(stats.kurtosis(rc.ravel())), float(np.abs(np.diff(cc, axis=0)).mean()),
                float(cc.mean()), float(cc.std()), float((cc > -400).mean())]
    # high-frequency energy ratio of the centre (FFT)
    sl = (slice(24, 56),) * 3
    F = np.abs(np.fft.fftn(r[sl])) ** 2
    fr = np.sqrt(sum(np.meshgrid(*[np.fft.fftfreq(32) ** 2] * 3, indexing='ij')))
    out += [float(F[fr > 0.3].sum() / (F.sum() + 1e-6)), float(F[(fr > 0.15) & (fr <= 0.3)].sum() / (F.sum() + 1e-6))]
    return out
X = np.array([f_one(cubes[n], res[n]) for n in range(len(cubes))], dtype=np.float32)
X = np.nan_to_num(X)
np.savez('data/research/X.npz', X=X, y=y, split=split, kinds=kinds)
print(X.shape)
