"""
farm/services/real_data_eval.py
─────────────────────────────────────────────────────────────────────────────
Descriptive + comparison statistics for IMPORTED real farm batches
(tag `[IMPORT:<tag>]`, see farm_data_import.py).

What it computes — and what it deliberately does NOT claim
  * per batch: days, survival, SGR, biomass gain, total feed, FCR (feed given up
    to the last growth record / biomass gain);
  * feed model vs. what the farmer actually fed, on days with a water-temperature
    record. This is a COMPARISON OF AMOUNTS, not an accuracy score: the farmer's
    feeding is not ground truth, and without a controlled trial nobody can say
    what FCR the recommended amounts would have produced;
  * nothing is reported when there is no imported data.
"""
from __future__ import annotations

import math
import statistics
from bisect import bisect_right

from farm.services.feed_calculator import (
    DEFAULT_FEEDING_PROFILES,
    _size_factor,
    _temperature_factor,
    select_profile_rate,
)
from farm.services.farm_data_import import tag_prefix
from farm.services.fcr_analytics import FCR_BENCHMARKS

PROFILES = [(p["min_temp_c"], p["max_temp_c"], p["feeding_rate_pct"]) for p in DEFAULT_FEEDING_PROFILES]


def interp_weight(day, w0_date, w0, records):
    """Linear interpolation of mean weight; flat after the last record."""
    pts = [(w0_date, w0)] + [(d, w) for d, w in records if d > w0_date]
    pts.sort()
    if day <= pts[0][0]:
        return pts[0][1]
    if day >= pts[-1][0]:
        return pts[-1][1]
    ds = [p[0] for p in pts]
    k = bisect_right(ds, day) - 1
    (d0, a), (d1, b) = pts[k], pts[k + 1]
    return a + (b - a) * (day - d0).days / (d1 - d0).days


def survivors_on(day, n0, records):
    """Step function: last known surviving_count on/before `day`, else initial."""
    best = n0
    for d, n in sorted(records):
        if d <= day:
            best = n
    return best


def batch_stats(batch) -> dict:
    """All per-batch numbers, from the database."""
    gr = list(batch.growth_records.order_by("date"))
    base = {"batch_id": batch.id, "ref": batch.notes.split("]")[1].lstrip("[") if "][" in batch.notes else str(batch.id),
            "species": batch.species, "pond": batch.pond.name,
            "initial_count": batch.initial_count,
            "initial_weight_g": float(batch.initial_avg_weight_g)}
    if not gr:
        return {**base, "usable": False, "reason": "no growth records"}
    last = gr[-1]
    days = (last.date - batch.stocking_date).days
    w0, w1 = base["initial_weight_g"], float(last.avg_weight_g)
    b0 = batch.initial_count * w0 / 1000
    b1 = last.surviving_count * w1 / 1000
    gain = b1 - b0
    feed = float(sum(f.feed_amount_kg for f in batch.feed_logs.filter(date__lte=last.date)))
    out = {**base, "usable": True, "days": days, "final_weight_g": w1,
           "survival": last.surviving_count / batch.initial_count,
           "initial_biomass_kg": b0, "final_biomass_kg": b1, "gain_kg": gain, "feed_kg": feed,
           "sgr_pct_day": 100 * (math.log(w1) - math.log(w0)) / days if days > 0 and w1 > 0 else None,
           "fcr": feed / gain if gain > 0 and feed > 0 else None,
           "n_growth_records": len(gr),
           "mortality_logged": sum(m.count for m in batch.mortality_logs.all()),
           "mortality_from_counts": batch.initial_count - last.surviving_count}
    bench = FCR_BENCHMARKS.get(batch.species, FCR_BENCHMARKS["other"])
    out["fcr_benchmark"] = (bench["optimal_low"], bench["optimal_high"])
    out["feed_model"] = feed_model_vs_actual(batch, gr)
    return out


def feed_model_vs_actual(batch, gr) -> dict:
    from farm.models import WeatherRecord
    temps = list(WeatherRecord.objects.filter(pond=batch.pond).order_by("timestamp"))
    rec = [(g.date, float(g.avg_weight_g)) for g in gr]
    cnt = [(g.date, g.surviving_count) for g in gr]
    actual = recommended = 0.0
    n_days = n_with_temp = 0
    for f in batch.feed_logs.filter(date__lte=gr[-1].date).order_by("date"):
        n_days += 1
        prior = [t for t in temps if t.timestamp.date() <= f.date]
        if not prior or (f.date - prior[-1].timestamp.date()).days > 1:
            continue
        t = float(prior[-1].water_temp_c)
        w = interp_weight(f.date, batch.stocking_date, float(batch.initial_avg_weight_g), rec)
        n = survivors_on(f.date, batch.initial_count, cnt)
        rate = select_profile_rate(t, PROFILES)
        r = n * w / 1000 * rate / 100 * _temperature_factor(t) * _size_factor(w)
        n_with_temp += 1
        actual += float(f.feed_amount_kg)
        recommended += r
    return {"feed_days": n_days, "days_compared": n_with_temp,
            "coverage": n_with_temp / n_days if n_days else 0.0,
            "actual_kg": actual, "recommended_kg": recommended,
            "ratio_actual_to_recommended": actual / recommended if recommended > 0 else None}


def summarise(stats: list[dict]) -> dict:
    ok = [s for s in stats if s.get("usable")]
    fcrs = [s["fcr"] for s in ok if s.get("fcr")]
    out = {"n_batches": len(stats), "n_usable": len(ok), "n_fcr": len(fcrs)}
    if fcrs:
        out.update(fcr_mean=statistics.fmean(fcrs), fcr_median=statistics.median(fcrs),
                   fcr_min=min(fcrs), fcr_max=max(fcrs),
                   fcr_sd=statistics.stdev(fcrs) if len(fcrs) > 1 else None)
    return out


def tagged_batches(tag: str | None):
    from farm.models import FishBatch
    qs = FishBatch.objects.select_related("pond")
    return list(qs.filter(notes__startswith=tag_prefix(tag)) if tag else qs.filter(notes__startswith="[IMPORT:"))
