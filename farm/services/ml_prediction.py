"""
farm/services/ml_prediction.py
=========================================================
Trains and selects the best regressor (RandomForest, GradientBoosting,
XGBoost, LinearRegression) — via cross-validated MAE — to predict a fish
batch's average weight (grams) ``PREDICTION_WINDOW_DAYS`` days ahead.
Falls back to a formula-based estimate (see growth_prediction.py) if
training/prediction fails.

CHANGES vs. the previous version (peer-review revision)
-------------------------------------------------------
1. **No more data leakage.** Real rows used to be duplicated 3x with
   ``np.tile`` *before* cross-validation, so identical rows landed in both
   the training and the test fold. Real rows are now weighted with
   ``sample_weight`` (``REAL_SAMPLE_WEIGHT``) instead, and every
   cross-validation is *grouped by batch* (``GroupKFold``) so rows of one
   batch never straddle train/test.
2. **Real-data metrics are reported separately.** ``compare_models_for_paper``
   now returns (a) synthetic-only CV, (b) synthetic->real transfer
   (trained on synthetic data only, tested on every real row) and
   (c) grouped CV on the real subset only, each as mean +/- std. If there is
   not enough real data it says so explicitly instead of silently falling
   back to synthetic numbers.
3. **One prediction window.** Targets are the weight ``PREDICTION_WINDOW_DAYS``
   days ahead. Real record pairs with a different gap are linearly rescaled
   to that horizon, and ``predict()`` divides by the same constant.
4. **Production and paper use the same model definitions**
   (``_make_candidates``) and the same seed (``RANDOM_SEED``).
5. **Synthetic data is fully specified** in ``SYNTHETIC_SPEC`` so it can be
   reproduced and quoted verbatim in the paper.
6. **The model now sees the current weight and learns the weight GAIN.** The
   previous feature set had no current weight and regressed the absolute
   next weight; on the synthetic data this was *worse than the naive
   "weight does not change" baseline* (MAE ~27-35 g vs ~17 g). The target is
   now ``gain = w(t+7d) - w(t)`` and the reported/predicted weight is
   ``w(t) + gain_hat``, so every model is directly comparable to persistence.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# ── Reproducibility constants (quote these in the paper) ──────────────────────
RANDOM_SEED = 42
CV_FOLDS = 5
PREDICTION_WINDOW_DAYS = 7          # horizon of the target variable
MAX_GAP_DAYS = 30                   # real record pairs further apart are skipped
MIN_REAL_ROWS = 10                  # below this, real data is not used at all
REAL_SAMPLE_WEIGHT = 3.0            # replaces the old np.tile(..., 3)
SYNTHETIC_N_SAMPLES = 300

# ── Species encoding map ──────────────────────────────────────────────────────
SPECIES_ENCODING: dict[str, int] = {
    "tilapia": 0,
    "catfish": 1,
    "carp":    2,
    "other":   3,
}

DEFAULT_MARKET_WEIGHT_G = 500.0

FEATURE_ORDER = [
    "age_days", "water_temp_c", "dissolved_oxygen", "ph",
    "feed_kg_7days", "species_encoded", "pond_area_m2", "survival_rate",
    "current_avg_weight_g",
]
CUR_IDX = FEATURE_ORDER.index("current_avg_weight_g")

# Exact description of the synthetic generator (for Section 4.3 / reproducibility).
SYNTHETIC_SPEC: dict[str, Any] = {
    "generator": "numpy.random.default_rng",
    "seed": RANDOM_SEED,
    "n_samples": SYNTHETIC_N_SAMPLES,
    "horizon_days": PREDICTION_WINDOW_DAYS,
    "feature_distributions": {
        "species_encoded": "Uniform{0,1,2,3}",
        "age_days": "UniformInt[10, 180)",
        "water_temp_c": "U(22.0, 32.0)",
        "dissolved_oxygen": "U(4.0, 9.0)",
        "ph": "U(6.5, 9.0)",
        "pond_area_m2": "U(200, 2000)",
        "survival_rate": "U(75, 99)",
        "feed_kg_7days": "U(1, 20)",
    },
    "base_daily_gain_g": {"tilapia": 3.5, "catfish": 2.8, "carp": 3.0, "other": 2.5},
    "temp_factor": "0.3 if T<18; 0.6 if T<22; 1.0 if T<=30; else 0.85",
    "do_factor": "min(DO/7, 1) if DO>=4 else 0.5",
    "daily_gain_g": "base_daily_gain * temp_factor * do_factor * U(0.85, 1.15)",
    "initial_weight_g": "U(5, 30)",
    "current_weight_g": "initial_weight + daily_gain * age_days",
    "target": "next_weight_g = current_weight_g + daily_gain_g * horizon_days "
              "(models are trained on gain = next - current; metrics are on weight)",
    "current_avg_weight_g": "feature = current_weight_g (derived above)",
    "features_without_causal_effect_by_construction": [
        "ph", "feed_kg_7days", "pond_area_m2", "survival_rate",
    ],
    "note": (
        "Targets are generated from species, age, water temperature and DO "
        "only. High R2 on this data therefore demonstrates that the learners "
        "recover the generator, NOT real-world predictive skill."
    ),
}


# ── Safe converters ───────────────────────────────────────────────────────────

def _safe_float(value, default: float = 0.0) -> float:
    if value is None: return default
    try: return float(value)
    except (ValueError, TypeError): return default

def _safe_int(value, default: int = 0) -> int:
    if value is None: return default
    try: return int(value)
    except (ValueError, TypeError): return default


# ── Feature extraction (For single batch prediction) ─────────────────────────

def _extract_features(batch) -> dict[str, float]:
    """Extract numeric features from a FishBatch instance safely."""
    from django.utils import timezone
    from django.db.models import Sum
    from ..models import WeatherRecord, FeedLog

    # Age
    age_days = max((timezone.now().date() - batch.stocking_date).days, 1) if batch.stocking_date else 1

    # Biomass & Growth
    biomass_kg = _safe_float(batch.latest_biomass_kg, 0.0)
    latest_growth = batch.growth_records.order_by("-date").first()

    surviving_count = (
        latest_growth.surviving_count
        if latest_growth and latest_growth.surviving_count is not None
        else _safe_int(batch.initial_count, 1)
    )
    current_avg_weight_g = (
        _safe_float(latest_growth.avg_weight_g)
        if latest_growth and latest_growth.avg_weight_g is not None
        else _safe_float(batch.initial_avg_weight_g)
    )

    # Survival rate
    initial_count = _safe_int(batch.initial_count, 1)
    survival_rate = min(max((surviving_count / initial_count * 100) if initial_count > 0 else 100.0, 0.0), 100.0)

    # Water quality
    water_temp_c, dissolved_oxygen, ph = 26.0, 6.5, 7.0
    if batch.pond is not None:
        latest_weather = WeatherRecord.objects.filter(pond=batch.pond).order_by("-timestamp").first()
        if latest_weather:
            water_temp_c     = _safe_float(latest_weather.water_temp_c, 26.0)
            dissolved_oxygen = _safe_float(latest_weather.dissolved_oxygen_mg_l, 6.5)
            ph               = _safe_float(latest_weather.ph, 7.0)

    # Feed last 7 days
    seven_days_ago = timezone.now().date() - timedelta(days=7)
    feed_kg_7days = _safe_float(
        FeedLog.objects.filter(batch=batch, date__gte=seven_days_ago).aggregate(total=Sum("feed_amount_kg"))["total"]
    )

    # Species & Pond
    species_encoded = SPECIES_ENCODING.get(batch.species or "other", 3)
    pond_area_m2 = _safe_float(batch.pond.area_m2, 500.0) if batch.pond else 500.0

    return {
        "age_days": age_days, "biomass_kg": biomass_kg, "current_avg_weight_g": current_avg_weight_g,
        "water_temp_c": water_temp_c, "dissolved_oxygen": dissolved_oxygen, "ph": ph,
        "feed_kg_7days": feed_kg_7days, "species_encoded": species_encoded,
        "pond_area_m2": pond_area_m2, "survival_rate": survival_rate,
    }


def _features_to_array(features: dict[str, float]) -> np.ndarray:
    return np.array([[features[k] for k in FEATURE_ORDER]], dtype=np.float64)


# ── Real training data (O(1) DB queries) ─────────────────────────────────────

@dataclass
class RealDataset:
    """Real (measured) training rows. ``groups`` = batch id, used for grouped CV."""
    X: np.ndarray = field(default_factory=lambda: np.empty((0, len(FEATURE_ORDER))))
    y: np.ndarray = field(default_factory=lambda: np.empty(0))        # weight at +PREDICTION_WINDOW_DAYS
    y_cur: np.ndarray = field(default_factory=lambda: np.empty(0))    # weight now (persistence baseline)
    groups: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=int))

    @property
    def n(self) -> int:
        return int(len(self.y))

    @property
    def n_batches(self) -> int:
        return int(len(set(self.groups.tolist())))


def _build_training_data() -> RealDataset:
    """
    Build the real-data training set from GrowthRecord pairs.

    Weather and feed logs are fetched in two queries and grouped in memory
    (avoids thousands of queries inside nested loops).

    The target is the average weight ``PREDICTION_WINDOW_DAYS`` days after the
    record. Consecutive records are rarely exactly 7 days apart, so the
    observed gain is linearly rescaled to the 7-day horizon:
        y = w_now + (w_next - w_now) * PREDICTION_WINDOW_DAYS / gap_days
    Pairs whose gap exceeds ``MAX_GAP_DAYS`` are skipped (the linear
    assumption is not defensible over long gaps).
    """
    from ..models import WeatherRecord, FeedLog, FishBatch

    weather_by_pond = defaultdict(list)
    for w in WeatherRecord.objects.all():
        if w.pond_id:
            weather_by_pond[w.pond_id].append(w)

    feed_by_batch = defaultdict(list)
    for f in FeedLog.objects.all():
        if f.batch_id:
            feed_by_batch[f.batch_id].append(f)

    X_rows: list[list[float]] = []
    y_vals: list[float] = []
    y_cur: list[float] = []
    groups: list[int] = []

    batches = FishBatch.objects.select_related("pond").prefetch_related("growth_records").all()

    for batch in batches:
        if batch.pond is None or batch.stocking_date is None:
            continue

        records = sorted(batch.growth_records.all(), key=lambda r: r.date)
        if len(records) < 2:
            continue

        init_count = _safe_int(batch.initial_count, 1)
        pond_weather = sorted(
            weather_by_pond.get(batch.pond_id, []),
            key=lambda w: w.timestamp,
            reverse=True,
        )
        batch_feeds = feed_by_batch.get(batch.id, [])
        pond_area = _safe_float(batch.pond.area_m2, 500.0)
        species_enc = SPECIES_ENCODING.get(batch.species or "other", 3)

        for curr, nxt in zip(records, records[1:]):
            avg_weight_g = _safe_float(curr.avg_weight_g)
            nxt_weight_g = _safe_float(nxt.avg_weight_g)
            if avg_weight_g <= 0 or nxt_weight_g <= 0:
                continue

            gap_days = (nxt.date - curr.date).days
            if gap_days < 1 or gap_days > MAX_GAP_DAYS:
                continue
            y_h = avg_weight_g + (nxt_weight_g - avg_weight_g) * PREDICTION_WINDOW_DAYS / gap_days

            surviving = _safe_int(curr.surviving_count, init_count)
            age_days = max((curr.date - batch.stocking_date).days, 1)
            survival_rate = min(max((surviving / init_count * 100) if init_count > 0 else 100.0, 0.0), 100.0)

            weather = next((w for w in pond_weather if w.timestamp.date() <= curr.date), None)
            water_temp_c     = _safe_float(weather.water_temp_c, 26.0) if weather else 26.0
            dissolved_oxygen = _safe_float(weather.dissolved_oxygen_mg_l, 6.5) if weather else 6.5
            ph               = _safe_float(weather.ph, 7.0) if weather else 7.0

            seven_days_ago = curr.date - timedelta(days=7)
            feed_7days = sum(
                _safe_float(f.feed_amount_kg)
                for f in batch_feeds
                if seven_days_ago <= f.date <= curr.date
            )

            X_rows.append([
                age_days, water_temp_c, dissolved_oxygen, ph,
                feed_7days, species_enc, pond_area, survival_rate, avg_weight_g,
            ])
            y_vals.append(y_h)
            y_cur.append(avg_weight_g)
            groups.append(int(batch.id))

    if not X_rows:
        return RealDataset()

    return RealDataset(
        X=np.array(X_rows, dtype=np.float64),
        y=np.array(y_vals, dtype=np.float64),
        y_cur=np.array(y_cur, dtype=np.float64),
        groups=np.array(groups, dtype=int),
    )


# ── Synthetic data (fully specified in SYNTHETIC_SPEC) ───────────────────────

def _generate_synthetic_data(
    n_samples: int = SYNTHETIC_N_SAMPLES,
    seed: int = RANDOM_SEED,
    with_current: bool = False,
):
    """
    Generate synthetic fish-growth data. See ``SYNTHETIC_SPEC`` for the exact
    distributions. Returns (X, y), or (X, y, y_current) if ``with_current``.
    """
    rng = np.random.default_rng(seed=seed)
    X_rows, y_vals, y_now = [], [], []

    for _ in range(n_samples):
        species_encoded  = int(rng.integers(0, 4))
        age_days         = int(rng.integers(10, 180))
        water_temp_c     = rng.uniform(22.0, 32.0)
        dissolved_oxygen = rng.uniform(4.0, 9.0)
        ph               = rng.uniform(6.5, 9.0)
        pond_area_m2     = rng.uniform(200.0, 2000.0)
        survival_rate    = rng.uniform(75.0, 99.0)
        feed_kg_7days    = rng.uniform(1.0, 20.0)

        base_growth = {0: 3.5, 1: 2.8, 2: 3.0, 3: 2.5}[species_encoded]
        temp_factor = 0.3 if water_temp_c < 18 else (0.6 if water_temp_c < 22 else (1.0 if water_temp_c <= 30 else 0.85))
        do_factor = min(dissolved_oxygen / 7.0, 1.0) if dissolved_oxygen >= 4.0 else 0.5
        daily_gain_g = base_growth * temp_factor * do_factor * rng.uniform(0.85, 1.15)

        initial_weight_g = rng.uniform(5.0, 30.0)
        current_weight_g = initial_weight_g + daily_gain_g * age_days
        next_weight_g = current_weight_g + daily_gain_g * PREDICTION_WINDOW_DAYS

        X_rows.append([age_days, water_temp_c, dissolved_oxygen, ph, feed_kg_7days,
                       float(species_encoded), pond_area_m2, survival_rate, current_weight_g])
        y_vals.append(next_weight_g)
        y_now.append(current_weight_g)

    X, y = np.array(X_rows, dtype=np.float64), np.array(y_vals, dtype=np.float64)
    if with_current:
        return X, y, np.array(y_now, dtype=np.float64)
    return X, y


# ── Model definitions (shared by production and the paper) ───────────────────

def _make_candidates() -> dict[str, Any]:
    """Return {name: sklearn Pipeline}. Single source of truth for hyper-parameters."""
    from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
    from sklearn.linear_model import LinearRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    candidates = {
        "RandomForest": Pipeline([("scaler", StandardScaler()), ("model", RandomForestRegressor(
            n_estimators=150, max_depth=12, min_samples_split=4, min_samples_leaf=2,
            random_state=RANDOM_SEED, n_jobs=-1))]),
        "GradientBoosting": Pipeline([("scaler", StandardScaler()), ("model", GradientBoostingRegressor(
            n_estimators=120, learning_rate=0.08, max_depth=5, subsample=0.85,
            random_state=RANDOM_SEED))]),
        "LinearRegression": Pipeline([("scaler", StandardScaler()), ("model", LinearRegression())]),
    }

    # XGBoost is optional — skip the candidate if it isn't installed.
    try:
        from xgboost import XGBRegressor
        candidates["XGBoost"] = Pipeline([
            ("scaler", StandardScaler()),
            ("model", XGBRegressor(
                n_estimators=150, learning_rate=0.08, max_depth=5,
                subsample=0.85, colsample_bytree=0.85, reg_lambda=1.0,
                random_state=RANDOM_SEED, n_jobs=-1, verbosity=0)),
        ])
    except ImportError:
        logger.warning("[ML] xgboost not installed — skipping XGBoost candidate. "
                       "Run `pip install xgboost` to enable it.")
    return candidates


def _assemble_training_set(real: RealDataset, X_synth: np.ndarray, y_synth: np.ndarray):
    """
    Combine real + synthetic rows WITHOUT duplicating any row.
    Real rows get ``REAL_SAMPLE_WEIGHT``; synthetic rows weight 1.
    Returns (X, y, sample_weight, groups, is_real). Each synthetic row is its
    own group; real rows are grouped by batch id (so grouped CV never splits a batch).
    """
    use_real = real.n >= MIN_REAL_ROWS
    if not use_real:
        n = len(y_synth)
        return (X_synth, y_synth, np.ones(n), -(np.arange(n) + 1), np.zeros(n, dtype=bool))

    X = np.vstack([real.X, X_synth])
    y = np.concatenate([real.y, y_synth])
    w = np.concatenate([np.full(real.n, REAL_SAMPLE_WEIGHT), np.ones(len(y_synth))])
    g = np.concatenate([real.groups, -(np.arange(len(y_synth)) + 1)])
    is_real = np.concatenate([np.ones(real.n, dtype=bool), np.zeros(len(y_synth), dtype=bool)])
    return X, y, w, g, is_real


# ── Metrics / CV helpers ──────────────────────────────────────────────────────

def _metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
    y_true, y_pred = np.asarray(y_true, float), np.asarray(y_pred, float)
    r2 = float(r2_score(y_true, y_pred)) if len(y_true) >= 2 else float("nan")
    return {
        "r2": r2,
        "mae": float(mean_absolute_error(y_true, y_pred)),
        "rmse": float(math.sqrt(mean_squared_error(y_true, y_pred))),
    }


def _summarise(fold_metrics: list[dict[str, float]]) -> dict[str, float]:
    """mean and sample std (ddof=1) of each metric across folds, ignoring NaN."""
    out: dict[str, float] = {"n_folds": len(fold_metrics)}
    for key in ("r2", "mae", "rmse"):
        vals = np.array([m[key] for m in fold_metrics if not math.isnan(m[key])], float)
        out[key] = float(vals.mean()) if len(vals) else float("nan")
        out[f"{key}_std"] = float(vals.std(ddof=1)) if len(vals) > 1 else 0.0
    return out


class _GainModel:
    """
    Wraps a sklearn Pipeline so it is trained on the weight GAIN
    (y - current weight) but predicts the absolute future weight
    (current weight + predicted gain). ``current_avg_weight_g`` must be
    column ``CUR_IDX`` of X.
    """
    def __init__(self, pipeline):
        self.pipeline = pipeline

    def fit(self, X, y, w=None):
        gain = np.asarray(y, float) - X[:, CUR_IDX]
        if w is None:
            self.pipeline.fit(X, gain)
        else:
            self.pipeline.fit(X, gain, model__sample_weight=w)
        return self

    def predict(self, X):
        return X[:, CUR_IDX] + self.pipeline.predict(X)

    @property
    def named_steps(self):
        return self.pipeline.named_steps


def _fit(pipeline, X, y, w=None):
    from sklearn.base import clone
    return _GainModel(clone(pipeline)).fit(X, y, w)


def _cv_folds(splitter, X, y, w, groups, pipeline, test_mask=None, return_oof=False):
    """
    Manual CV loop (sample-weighted training, UNweighted testing).
    With ``return_oof`` also returns (oof_index, oof_prediction) so callers can
    run paired tests on the pooled out-of-fold errors.
    """
    fold_metrics, oof_idx, oof_pred = [], [], []
    for tr, te in splitter.split(X, y, groups):
        if test_mask is not None:
            te = te[test_mask[te]]
            if len(te) == 0:
                continue
        model = _fit(pipeline, X[tr], y[tr], w[tr])
        pred = model.predict(X[te])
        fold_metrics.append(_metrics(y[te], pred))
        oof_idx.append(te)
        oof_pred.append(pred)
    if return_oof:
        if not oof_idx:
            return fold_metrics, np.empty(0, int), np.empty(0)
        return fold_metrics, np.concatenate(oof_idx), np.concatenate(oof_pred)
    return fold_metrics


def _wilcoxon_vs_persistence(y, X, oof_idx, oof_pred) -> float | None:
    """
    Paired Wilcoxon signed-rank test (two-sided) on per-sample absolute errors:
    model vs. the persistence baseline ("weight does not change"), pooled over
    all out-of-fold predictions. Returns the p-value (None if not computable).
    NOTE: rows of one batch are not independent, so for real data this p-value
    is optimistic; report it together with the grouped-CV mean +/- std.
    """
    try:
        from scipy.stats import wilcoxon
        if len(oof_idx) < 10:
            return None
        err_model = np.abs(y[oof_idx] - oof_pred)
        err_base = np.abs(y[oof_idx] - X[oof_idx, CUR_IDX])
        if np.allclose(err_model, err_base):
            return None
        return float(wilcoxon(err_model, err_base).pvalue)
    except Exception:
        return None


# ── Main predictor class ──────────────────────────────────────────────────────

class MLGrowthPredictor:
    _cache_lock = threading.Lock()
    _cached_model      = None
    _cached_model_name = ""
    _cached_score      = 0.0
    _cached_n_samples  = 0
    _cache_expiry      = 0.0

    CACHE_TTL_SECONDS = 300  # 5 minutes

    FEATURE_NAMES = list(FEATURE_ORDER)

    def _train(self) -> tuple[Any, str, float, int]:
        """Train all candidates, pick lowest grouped-CV MAE, refit on everything."""
        from sklearn.model_selection import GroupKFold
        import warnings
        warnings.filterwarnings("ignore")

        real = _build_training_data()
        X_synth, y_synth = _generate_synthetic_data()
        X, y, w, groups, _ = _assemble_training_set(real, X_synth, y_synth)

        n_groups = len(set(groups.tolist()))
        cv_folds = max(2, min(CV_FOLDS, n_groups))
        splitter = GroupKFold(n_splits=cv_folds)

        best_model, best_name, best_score, best_mae = None, "", -999.0, float("inf")
        for name, pipeline in _make_candidates().items():
            try:
                summary = _summarise(_cv_folds(splitter, X, y, w, groups, pipeline))
                # Select by lowest MAE (error in grams is more decision-relevant
                # than R2 alone); R2 is still tracked for reporting.
                if summary["mae"] < best_mae:
                    best_mae, best_score, best_name, best_model = summary["mae"], summary["r2"], name, pipeline
            except Exception as e:
                logger.warning(f"[ML] {name} CV failed: {e}")

        if best_model is not None:
            best_model = _fit(best_model, X, y, w)

        n_real_used = real.n if real.n >= MIN_REAL_ROWS else 0
        return best_model, best_name, max(best_score, 0.0), n_real_used

    def _get_feature_importance(self, model) -> dict[str, float]:
        try:
            inner = model.named_steps["model"]
            if hasattr(inner, "feature_importances_"):
                return {name: round(float(imp), 4) for name, imp in zip(self.FEATURE_NAMES, inner.feature_importances_)}
        except Exception: pass
        return {}

    def _is_cache_valid(self) -> bool:
        return self.__class__._cached_model is not None and time.time() < self.__class__._cache_expiry

    def predict(self, batch) -> dict[str, Any]:
        """Main prediction method with thread-safe caching."""
        from django.conf import settings

        features = _extract_features(batch)
        X_input  = _features_to_array(features)

        model, model_name, score, n_real = None, "", 0.0, 0

        if self._is_cache_valid():
            model, model_name, score, n_real = (
                self.__class__._cached_model, self.__class__._cached_model_name,
                self.__class__._cached_score, self.__class__._cached_n_samples
            )
        else:
            with self.__class__._cache_lock:
                if self._is_cache_valid():
                    model, model_name, score, n_real = (
                        self.__class__._cached_model, self.__class__._cached_model_name,
                        self.__class__._cached_score, self.__class__._cached_n_samples
                    )
                else:
                    try:
                        model, model_name, score, n_real = self._train()
                        self.__class__._cached_model      = model
                        self.__class__._cached_model_name = model_name
                        self.__class__._cached_score      = score
                        self.__class__._cached_n_samples  = n_real
                        self.__class__._cache_expiry      = time.time() + self.CACHE_TTL_SECONDS
                    except Exception as e:
                        logger.error(f"[ML] Training failed: {e}")
                        return self._fallback_prediction(batch, features)

        if model is None:
            return self._fallback_prediction(batch, features)

        try:
            predicted_weight_g = max(float(model.predict(X_input)[0]), features["current_avg_weight_g"])
        except Exception as e:
            logger.error(f"[ML] Prediction failed: {e}")
            return self._fallback_prediction(batch, features)

        current_weight_g = features["current_avg_weight_g"]
        weight_gain_g = max(predicted_weight_g - current_weight_g, 0.1)

        # The model's target is the weight PREDICTION_WINDOW_DAYS ahead (see
        # _build_training_data / _generate_synthetic_data), so this division is
        # consistent with how the training targets were constructed.
        predicted_daily_gain_g = round(weight_gain_g / PREDICTION_WINDOW_DAYS, 2)

        market_weight_g = float(getattr(settings, "DEFAULT_MARKET_WEIGHT_G", 500.0))
        remaining_g = max(market_weight_g - current_weight_g, 0.0)
        days_to_market = 0 if remaining_g == 0 else int(math.ceil(remaining_g / max(predicted_daily_gain_g, 0.1)))

        data_confidence = min(n_real / 50.0, 1.0)
        confidence_score = max(0.0, min(1.0, round(score * 0.7 + data_confidence * 0.3, 3)))

        return {
            "predicted_weight_g": round(predicted_weight_g, 2),
            "current_avg_weight_g": round(current_weight_g, 2),
            "predicted_daily_gain_g": predicted_daily_gain_g,
            "days_to_market": days_to_market,
            "estimated_harvest_date": date.today() + timedelta(days=days_to_market),
            "target_market_weight_g": market_weight_g,
            "model_used": model_name,
            "r2_score": round(score, 4),
            "confidence_score": confidence_score,
            "training_samples_real": n_real,
            "training_samples_synthetic": SYNTHETIC_N_SAMPLES,
            "feature_importance": self._get_feature_importance(model),
            "features_used": {k: round(v, 2) for k, v in features.items()},
            "fallback": False,
        }

    def _fallback_prediction(self, batch, features: dict) -> dict[str, Any]:
        """Formula-based fallback when ML fails."""
        from django.conf import settings
        try:
            from .growth_prediction import predict_batch_growth
            result = predict_batch_growth(batch)
        except Exception as e:
            logger.error(f"[ML] Fallback failed: {e}")
            current_weight = features.get("current_avg_weight_g", 0.0)
            market_weight = float(getattr(settings, "DEFAULT_MARKET_WEIGHT_G", 500.0))
            remaining = max(market_weight - current_weight, 0.0)
            return {
                "predicted_weight_g": round(current_weight + 21.0, 2), "current_avg_weight_g": round(current_weight, 2),
                "predicted_daily_gain_g": 3.0, "days_to_market": int(math.ceil(remaining / 3.0)) if remaining > 0 else 0,
                "estimated_harvest_date": date.today() + timedelta(days=int(math.ceil(remaining / 3.0)) if remaining > 0 else 0),
                "target_market_weight_g": market_weight, "model_used": "Formula (emergency)", "r2_score": 0.0,
                "confidence_score": 0.3, "training_samples_real": 0, "training_samples_synthetic": 0,
                "feature_importance": {}, "features_used": features, "fallback": True,
            }

        result.update({
            "model_used": "Formula (fallback)", "r2_score": 0.0, "confidence_score": 0.5,
            "training_samples_real": 0, "training_samples_synthetic": 0,
            "feature_importance": {}, "features_used": features, "fallback": True,
        })
        return result


# ── Convenience & Utilities ───────────────────────────────────────────────────

def ml_predict_batch_growth(batch) -> dict[str, Any]:
    return MLGrowthPredictor().predict(batch)


def _row(name: str, summary: dict[str, float], p_vs_persistence: float | None = None) -> dict[str, Any]:
    return {
        "p_vs_persistence": None if p_vs_persistence is None else float(f"{p_vs_persistence:.3g}"),
        "name": name,
        "r2": round(summary["r2"], 4), "r2_std": round(summary["r2_std"], 4),
        "mae": round(summary["mae"], 2), "mae_std": round(summary["mae_std"], 2),
        "rmse": round(summary["rmse"], 2), "rmse_std": round(summary["rmse_std"], 2),
        "n_folds": summary["n_folds"],
    }


def compare_models_for_paper() -> dict[str, Any]:
    """
    Evaluate every candidate model and return paper-ready metrics (mean +/- std).

    Three separate evaluations, none of which duplicates a row across the
    train/test boundary:

    A. ``synthetic_cv``       k-fold CV on the synthetic data only
                              (in-distribution; recovers the generator).
    B. ``real_transfer``      train on synthetic data ONLY, test on every real
                              row (needs >= MIN_REAL_ROWS real rows).
    C. ``real_grouped_cv``    GroupKFold by batch; train = synthetic + real
                              train-batches (real weighted), test = held-out
                              real batches only. ``real_only_cv`` is the same
                              without synthetic rows, to isolate their effect.

    Also returns naive baselines (persistence: "weight will not change").
    ``models`` / ``best_model`` keep the old keys (= synthetic CV) for
    backwards compatibility.
    """
    from sklearn.model_selection import GroupKFold, KFold
    import warnings
    warnings.filterwarnings("ignore")

    real = _build_training_data()
    X_s, y_s, cur_s = _generate_synthetic_data(with_current=True)
    candidates = _make_candidates()

    # ── A. Synthetic-only CV ────────────────────────────────────────────────
    kf = KFold(n_splits=CV_FOLDS, shuffle=True, random_state=RANDOM_SEED)
    w_s = np.ones(len(y_s))
    synthetic_rows, best_name, best_mae = [], "", float("inf")
    for name, pipe in candidates.items():
        folds, oi, op = _cv_folds(kf, X_s, y_s, w_s, np.arange(len(y_s)), pipe, return_oof=True)
        s = _summarise(folds)
        synthetic_rows.append(_row(name, s, _wilcoxon_vs_persistence(y_s, X_s, oi, op)))
        if s["mae"] < best_mae:
            best_mae, best_name = s["mae"], name

    persistence_synth = _metrics(y_s, cur_s)
    # Naive baseline as a pseudo-model row, so the table shows whether ML beats "no change".
    synthetic_rows.append({
        "name": "Persistence (baseline)",
        "r2": round(persistence_synth["r2"], 4), "r2_std": 0.0,
        "mae": round(persistence_synth["mae"], 2), "mae_std": 0.0,
        "rmse": round(persistence_synth["rmse"], 2), "rmse_std": 0.0, "n_folds": 0,
    })

    # ── B & C. Real-data evaluation ────────────────────────────────────────
    real_eval: dict[str, Any]
    if real.n < MIN_REAL_ROWS or real.n_batches < 2:
        real_eval = {
            "available": False,
            "reason": (f"only {real.n} usable real rows from {real.n_batches} batch(es); "
                       f"need >= {MIN_REAL_ROWS} rows from >= 2 batches. All reported "
                       f"metrics are therefore on SYNTHETIC data and must not be "
                       f"presented as real-world validation."),
        }
    else:
        transfer_rows, grouped_rows, real_only_rows = [], [], []
        k_real = max(2, min(CV_FOLDS, real.n_batches))
        gkf = GroupKFold(n_splits=k_real)
        w_real = np.ones(real.n)

        X_all, y_all, w_all, g_all, is_real = _assemble_training_set(real, X_s, y_s)

        for name, pipe in candidates.items():
            # B. synthetic -> real transfer
            m = _fit(pipe, X_s, y_s, w_s)
            transfer_rows.append({"name": name, **{k: round(v, 4) for k, v in
                                  _metrics(real.y, m.predict(real.X)).items()}})
            # C. grouped CV, test on real batches only
            f1, oi1, op1 = _cv_folds(gkf, X_all, y_all, w_all, g_all, pipe, test_mask=is_real, return_oof=True)
            grouped_rows.append(_row(name, _summarise(f1), _wilcoxon_vs_persistence(y_all, X_all, oi1, op1)))
            f2, oi2, op2 = _cv_folds(gkf, real.X, real.y, w_real, real.groups, pipe, return_oof=True)
            real_only_rows.append(_row(name, _summarise(f2), _wilcoxon_vs_persistence(real.y, real.X, oi2, op2)))

        real_eval = {
            "available": True,
            "n_rows": real.n, "n_batches": real.n_batches, "k_folds": k_real,
            "real_transfer": transfer_rows,
            "real_grouped_cv": grouped_rows,
            "real_only_cv": real_only_rows,
            "persistence_baseline_real": {k: round(v, 4) for k, v in _metrics(real.y, real.y_cur).items()},
        }

    return {
        # backwards-compatible keys (synthetic CV, now with std)
        "models": synthetic_rows, "best_model": best_name,
        "synthetic_cv": {"k_folds": CV_FOLDS, "seed": RANDOM_SEED, "models": synthetic_rows},
        "real_eval": real_eval,
        "baselines": {"persistence_synthetic": {k: round(v, 4) for k, v in persistence_synth.items()}},
        "dataset_info": {
            "real_samples": real.n, "real_batches": real.n_batches,
            "real_used_in_training": real.n >= MIN_REAL_ROWS,
            "synthetic_samples": SYNTHETIC_N_SAMPLES,
            "total_samples": int(len(y_s) + (real.n if real.n >= MIN_REAL_ROWS else 0)),
            "features": len(FEATURE_ORDER), "feature_names": list(FEATURE_ORDER),
            "random_seed": RANDOM_SEED, "cv_folds": CV_FOLDS,
            "prediction_window_days": PREDICTION_WINDOW_DAYS,
            "max_gap_days": MAX_GAP_DAYS, "real_sample_weight": REAL_SAMPLE_WEIGHT,
        },
        "synthetic_spec": SYNTHETIC_SPEC,
    }
