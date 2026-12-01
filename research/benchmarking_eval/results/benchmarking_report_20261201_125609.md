# Performance Benchmarking Report

**Run date:** 2026-12-01 12:57

**System:** {'cpu_model': 'Intel64 Family 6 Model 142 Stepping 10, GenuineIntel', 'cpu_cores_logical': 8, 'cpu_cores_physical': 4, 'cpu_freq_mhz': 1696.0, 'gpu': 'none used (all models run on CPU)', 'total_ram_gb': 7.85, 'available_ram_gb': 1.42, 'ram_usage_pct': 81.9, 'python_process_mb': 139.86, 'platform': 'Windows (11)', 'python_version': '3.14.5', 'django_version': '5.2', 'scikit_learn_version': '1.8.0', 'numpy_version': '2.4.4', 'db_backend': 'postgresql', 'benchmark_at': '2026-12-01T18:56:09.289723'}

## A. Experimental setup

| Item | Value |
|---|---|
| cpu_model | Intel64 Family 6 Model 142 Stepping 10, GenuineIntel |
| cpu_cores_physical | 4 |
| cpu_cores_logical | 8 |
| cpu_freq_mhz | 1696.0 |
| gpu | none used (all models run on CPU) |
| total_ram_gb | 7.85 |
| platform | Windows (11) |
| python_version | 3.14.5 |
| django_version | 5.2 |
| scikit_learn_version | 1.8.0 |
| numpy_version | 2.4.4 |
| db_backend | postgresql |
| measured iterations / warm-up | 30 / 5 (cold ML: 5, no warm-up) |
| CPU sampling thread | off (avoids distorting sub-ms timings) |
| ML random seed | 42 (see ml_prediction.RANDOM_SEED) |

Timing uses `time.perf_counter()` around the operation only; DB queries are counted with Django `CaptureQueriesContext` (this adds a small logging overhead).

## B. Controlled benchmark — per operation (ms, successful runs)

| Operation | n | Mean ± SD | 95 % CI (±) | Median | P95 | P99 | Min–Max | DB queries (mean) | Mem Δ (MB) |
|---|---|---|---|---|---|---|---|---|---|
| ml_prediction_warm | 30/30 | 6.019 ± 0.577 | 0.216 | 6.069 | 6.640 | 7.556 | 4.722–7.839 | 4 | 0.0 |
| ml_prediction_cold | 5/5 | 2556.865 ± 110.963 | 137.779 | 2520.817 | 2687.971 | 2695.640 | 2452.324–2697.557 | 8 | 1.806 |
| feed_calculation | 30/30 | 8.677 ± 1.386 | 0.518 | 8.621 | 8.963 | 13.597 | 7.156–15.476 | 6 | 0.0 |
| alert_generation_normal | 30/30 | 0.288 ± 0.031 | 0.011 | 0.281 | 0.340 | 0.402 | 0.263–0.418 | 0 | 0.0 |
| alert_generation_abnormal | 30/30 | 9.589 ± 1.490 | 0.557 | 9.415 | 10.686 | 14.716 | 6.931–16.315 | 8 | 0.0 |
| db_queries | 30/30 | 12.429 ± 2.223 | 0.830 | 12.002 | 15.915 | 19.011 | 9.299–20.226 | 7 | 0.0 |
| api_serialization | 30/30 | 4.893 ± 0.755 | 0.282 | 4.834 | 5.272 | 7.573 | 3.879–8.458 | 3 | 0.0 |

Interpretation notes:

- `ml_prediction_warm` = model served from the 5-minute in-process cache; `ml_prediction_cold` includes training + cross-validation of all candidates.
- `alert_generation_normal`: no threshold is crossed, so 0 queries is correct and the time is a pure comparison. `alert_generation_abnormal`: alerts are created inside a rolled-back transaction with the e-mail send stubbed — **SMTP latency is not included**, although in production the send is synchronous inside the API request.
- Operations differ in nature; a pooled average across them is meaningless and is deliberately not reported.


## C. Real Production Usage Stats

No `PerformanceLog` entries found — this means the `benchmark_view` decorator (in `farm/services/benchmarking.py`) hasn't been applied to live views yet, or the app hasn't received real traffic. Section B above (controlled benchmark) is the primary evidence for the paper in the meantime. To populate this section: apply `@benchmark_view` to key view functions and let the app run under normal/real usage for a while, then re-run this command.

## Notes for the paper

- Section B gives controlled, reproducible latency figures suitable for a 'Performance Testing' subsection (point #16) — response time, P95/P99 tail latency, and per-operation memory/DB-query cost.
- Section C (if populated) gives real-world evidence of production behavior, strengthening the benchmarking module claim (point #11).
