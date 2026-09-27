"""
Trains the HS-code auto-suggestion classifier: TF-IDF vectorizer +
Multinomial Naive Bayes over free-text product descriptions -> HS code.

Deliberately classical/explainable rather than a deep NLP model — a
compliance officer can inspect which n-grams drove a suggestion, which
matters more here than squeezing out a few extra points of accuracy.

Output: ml_training/models/hs_code_classifier.joblib
  -> copy into customs/ml/artifacts/
"""
from pathlib import Path

import joblib
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.naive_bayes import MultinomialNB
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report

DATA_PATH = Path(__file__).resolve().parent / "data" / "synthetic_shipments.csv"
MODEL_OUT_DIR = Path(__file__).resolve().parent / "models"
MODEL_OUT_DIR.mkdir(exist_ok=True)


def main():
    df = pd.read_csv(DATA_PATH, dtype={"hs_code": str})

    hs_descriptions = df.drop_duplicates("hs_code").set_index("hs_code")["hs_avg_unit_price"].to_frame()
    # description text lookup is the actual tariff description, not price —
    # rebuild from the original catalogue text via first occurrence.
    desc_lookup = df.drop_duplicates("hs_code")[["hs_code"]].copy()
    # product_description column holds the free-text phrase, not the tariff
    # description — recover a representative tariff-style description per
    # HS code by taking the most common associated phrase's category name.
    hs_desc_map = (
        df.groupby("hs_code")["product_description"]
        .agg(lambda s: s.mode().iloc[0])
        .to_dict()
    )

    X_train, X_test, y_train, y_test = train_test_split(
        df["product_description"], df["hs_code"], test_size=0.2, random_state=42, stratify=df["hs_code"]
    )

    vectorizer = TfidfVectorizer(ngram_range=(1, 2), min_df=1, max_features=2000)
    X_train_vec = vectorizer.fit_transform(X_train)
    X_test_vec = vectorizer.transform(X_test)

    model = MultinomialNB(alpha=0.3)
    model.fit(X_train_vec, y_train)

    preds = model.predict(X_test_vec)
    print(classification_report(y_test, preds, digits=3, zero_division=0))

    bundle = {
        "vectorizer": vectorizer,
        "model": model,
        "hs_descriptions": hs_desc_map,
        "version": "tfidf_nb_v1",
    }
    out_path = MODEL_OUT_DIR / "hs_code_classifier.joblib"
    joblib.dump(bundle, out_path)
    print(f"Saved HS-code classifier bundle to {out_path}")


if __name__ == "__main__":
    main()
