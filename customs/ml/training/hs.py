"""HS-code recommendation: train, select and evaluate.

Baseline  : TF-IDF (word 1-2 grams) + Multinomial Naive Bayes   (the original model)
Challenger: TF-IDF (word + character n-grams) + Logistic Regression

Selection rule (decided on the VALIDATION split only): deploy the challenger
only if its validation top-1 accuracy beats the baseline by >= 0.5 points,
otherwise keep the simpler baseline. The TEST split is touched once, for the
report.
"""
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import FeatureUnion, Pipeline

SEED = 42
MARGIN = 0.005


def baseline_pipeline():
    return Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)),
        ("clf", MultinomialNB(alpha=0.3)),
    ])


def challenger_pipeline():
    return Pipeline([
        ("tfidf", FeatureUnion([
            ("word", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)),
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, lowercase=True)),
        ])),
        ("clf", LogisticRegression(C=20.0, max_iter=3000, random_state=SEED)),
    ])


def topk_accuracy(proba, classes, y_true, k):
    top = np.argsort(-proba, axis=1)[:, :k]
    classes = np.asarray(classes)
    hits = [(y in classes[row]) for y, row in zip(y_true, top)]
    return float(np.mean(hits))


def _metrics(pipe, X, y, k_values=(1, 3, 5)):
    proba = pipe.predict_proba(X)
    classes = pipe.classes_
    out = {f"top{k}": topk_accuracy(proba, classes, y, k) for k in k_values}
    pred = classes[proba.argmax(axis=1)]
    p, r, f, _ = precision_recall_fscore_support(y, pred, average="macro", zero_division=0)
    out.update(macro_precision=float(p), macro_recall=float(r), macro_f1=float(f))
    return out, proba, pred


def train_and_evaluate(df, split, sample_weight_col=None):
    train, val, test = (df[split == s] for s in ("train", "val", "test"))
    Xtr, ytr = train["product_description"].astype(str), train["hs_code"]
    Xva, yva = val["product_description"].astype(str), val["hs_code"]
    Xte, yte = test["product_description"].astype(str), test["hs_code"]
    fit_kw = {}
    if sample_weight_col and sample_weight_col in train.columns:
        fit_kw["clf__sample_weight"] = train[sample_weight_col].astype(float).values

    candidates = {"tfidf_nb_baseline": baseline_pipeline(), "tfidf_char_logreg": challenger_pipeline()}
    val_scores, fitted = {}, {}
    for name, pipe in candidates.items():
        pipe.fit(Xtr, ytr, **fit_kw)
        fitted[name] = pipe
        val_scores[name] = _metrics(pipe, Xva, yva)[0]

    chosen = "tfidf_nb_baseline"
    if val_scores["tfidf_char_logreg"]["top1"] >= val_scores["tfidf_nb_baseline"]["top1"] + MARGIN:
        chosen = "tfidf_char_logreg"

    # --- test report (all candidates, chosen one flagged) ---
    seen_texts = set(Xtr.str.lower())
    novel_mask = ~Xte.str.lower().isin(seen_texts)
    candidates_report = {}
    for name, pipe in fitted.items():
        m, proba, pred = _metrics(pipe, Xte, yte)
        m["top1_on_novel_text"] = float(np.mean(pred[novel_mask.values] == yte.values[novel_mask.values])) if novel_mask.any() else None
        candidates_report[name] = {"validation": val_scores[name], "test": m}

    pipe = fitted[chosen]
    m, proba, pred = _metrics(pipe, Xte, yte)
    classes = list(pipe.classes_)
    cm = confusion_matrix(yte, pred, labels=classes)
    conf = proba.max(axis=1)
    coverage = []
    for t in (0.3, 0.5, 0.7, 0.9):
        sel = conf >= t
        coverage.append({"min_confidence": t, "coverage": float(sel.mean()),
                         "top1_accuracy": float(np.mean(pred[sel] == yte.values[sel])) if sel.any() else None})

    report = {
        "model": "hs", "chosen": chosen,
        "selection_rule": f"challenger deployed only if validation top-1 beats baseline by >= {MARGIN * 100:.1f} points",
        "n_train": int(len(train)), "n_val": int(len(val)), "n_test": int(len(test)),
        "n_classes": len(classes),
        "test": m,
        "test_exact_duplicate_rate": float(1 - novel_mask.mean()),
        "candidates": candidates_report,
        "confidence_vs_accuracy": coverage,
        "mean_confidence": float(conf.mean()),
        "confusion_matrix": {"labels": classes, "matrix": cm.tolist()},
        "limitations": [
            "Trained on simulated product phrases (6 per HS code plus random modifiers/typos); real declarations are far more varied.",
            f"Only {len(classes)} HS codes are modelled; the real tariff has thousands.",
            "A suggestion is decision support only - it is not an official classification ruling.",
        ],
    }
    return pipe, report
