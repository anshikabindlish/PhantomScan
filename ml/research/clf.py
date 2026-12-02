import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.metrics import roc_auc_score
d = np.load('X.npz'); X, y, s, k = d['X'], d['y'], d['split'], d['kinds']
tr, va, te = s == 'train', s == 'val', s == 'test'
models = {
  'logreg': make_pipeline(StandardScaler(), LogisticRegression(C=0.3, max_iter=2000, class_weight='balanced')),
  'rf': RandomForestClassifier(n_estimators=500, min_samples_leaf=3, class_weight='balanced', random_state=0, n_jobs=1),
  'hgb': HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=300, class_weight='balanced', random_state=0),
}
best, best_auc = None, -1
for n, m in models.items():
    m.fit(X[tr], y[tr]); a = roc_auc_score(y[va], m.predict_proba(X[va])[:, 1])
    print('val AUC %-7s %.3f' % (n, a))
    if a > best_auc: best, best_auc = n, a
print('chosen on validation:', best)
# ---- ONE test evaluation of the model chosen on validation ----
m = models[best]
p = m.predict_proba(X[te])[:, 1]; yt = y[te]; kt = k[te]
print('TEST AUC (%s, chosen on val): %.3f  n=%d (%d tampered)' % (best, roc_auc_score(yt, p), te.sum(), yt.sum()))
for a, b in [('FM', 'TM'), ('FB', 'RAND')]:
    mm = np.isin(kt, [a, b]); print('  %s vs %s AUC %.3f' % (a, b, roc_auc_score((kt[mm] == a).astype(int), p[mm])))
pred = p >= 0.5
print('  at 0.5: recall %.2f, false-positive rate %.2f' % (pred[yt == 1].mean(), pred[yt == 0].mean()))
