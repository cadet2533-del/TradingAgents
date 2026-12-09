"""Train-only directional classifiers and validation-only execution cutoffs."""

from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from trading_lab.futures.statistics import skill_test

MODEL_NAMES = ("logistic", "catboost", "lightgbm")
CUTS = (.45, .55, .65)


def target(values):
    return np.where(values > .0015, 2, np.where(values < -.0015, 0, 1)).astype(np.int8)


def sampled(features, returns, mask, maximum, seed):
    rng = np.random.default_rng(seed)
    matrices, outcomes = [], []
    for feature, raw in zip(features, returns, strict=True):
        candidates = np.flatnonzero(mask & np.isfinite(raw) & np.isfinite(feature).all(axis=1))
        if len(candidates) > maximum:
            candidates = np.sort(rng.choice(candidates, maximum, replace=False))
        matrices.append(feature[candidates])
        outcomes.append(target(raw[candidates]))
    return np.concatenate(matrices), np.concatenate(outcomes)


def model_values():
    return {
        "logistic": make_pipeline(StandardScaler(), LogisticRegression(max_iter=100, random_state=17)),
        "catboost": CatBoostClassifier(iterations=100, depth=5, learning_rate=.08,
                                       loss_function="MultiClass", verbose=False, random_seed=17,
                                       thread_count=3, allow_writing_files=False),
        "lightgbm": LGBMClassifier(n_estimators=100, num_leaves=15, max_depth=5, learning_rate=.08,
                                   random_state=17, n_jobs=3, verbosity=-1),
    }


def fit_predict(features, returns, masks, week):
    X, y = sampled(features, returns, masks["train"], 20_000, 17)
    priors = np.bincount(y, minlength=3) / len(y)
    for name, model in model_values().items():
        model.fit(X, y)
        predictions = np.full(returns.shape + (3,), np.nan, np.float32)
        for i, feature in enumerate(features):
            valid = np.flatnonzero(np.isfinite(feature).all(axis=1) & ~masks["train"])
            for part in np.array_split(valid, max(1, len(valid) // 50_000)):
                if name == "lightgbm":
                    predictions[i, part] = model.booster_.predict(feature[part], num_threads=3)
                elif len(part):
                    predictions[i, part] = model.predict_proba(feature[part])
        diagnostics = {}
        for label in ("validation", "holdout"):
            selected = np.isfinite(predictions[:, :, 0]) & np.isfinite(returns) & masks[label]
            w = np.broadcast_to(week, returns.shape)[selected]
            diagnostics[label] = skill_test(target(returns[selected]), predictions[selected], priors, w - w.min())
        yield name, predictions, diagnostics, len(y), priors.tolist()


def votes_for(predictions, cutoff):
    bearish, flat, bullish = np.moveaxis(predictions, -1, 0)
    long = (bullish >= cutoff) & (bullish > bearish) & (bullish > flat)
    short = (bearish >= cutoff) & (bearish > bullish) & (bearish > flat)
    return long.astype(np.int8) - short.astype(np.int8)
