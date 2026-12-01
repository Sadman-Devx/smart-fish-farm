# Performance Benchmarking Report

**Run date:** 2026-12-01 12:55

**System:** {'cpu_model': 'Intel64 Family 6 Model 142 Stepping 10, GenuineIntel', 'cpu_cores_logical': 8, 'cpu_cores_physical': 4, 'cpu_freq_mhz': 1696.0, 'gpu': 'none used (all models run on CPU)', 'total_ram_gb': 7.85, 'available_ram_gb': 1.45, 'ram_usage_pct': 81.5, 'python_process_mb': 139.57, 'platform': 'Windows (11)', 'python_version': '3.14.5', 'django_version': '5.2', 'scikit_learn_version': '1.8.0', 'numpy_version': '2.4.4', 'db_backend': 'postgresql', 'benchmark_at': '2026-12-01T18:54:21.451583'}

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
| ml_prediction_warm | 30/30 | 7.098 ± 2.274 | 0.849 | 6.394 | 10.720 | 14.856 | 4.959–16.308 | 4 | 0.0 |
| ml_prediction_cold | 5/5 | 3376.191 ± 612.977 | 761.111 | 3068.372 | 4204.317 | 4327.823 | 2875.788–4358.700 | 8 | 1.638 |
| feed_calculation | 30/30 | 10.104 ± 4.309 | 1.609 | 8.877 | 15.308 | 26.939 | 7.691–31.010 | 6 | 0.0 |
| alert_generation_normal | 30/30 | 0.286 ± 0.038 | 0.014 | 0.282 | 0.346 | 0.358 | 0.211–0.362 | 0 | 0.0 |
| alert_generation_abnormal | 30/30 | 10.708 ± 4.066 | 1.518 | 9.466 | 20.368 | 24.649 | 6.445–24.733 | 8 | 0.0 |
| db_queries | 30/30 | 12.930 ± 4.074 | 1.521 | 11.855 | 19.603 | 28.800 | 10.794–30.659 | 7 | 0.0 |
| api_serialization | 30/30 | 5.274 ± 1.407 | 0.525 | 4.992 | 8.079 | 10.458 | 4.103–10.639 | 3 | 0.0 |

Interpretation notes:

- `ml_prediction_warm` = model served from the 5-minute in-process cache; `ml_prediction_cold` includes training + cross-validation of all candidates.
- `alert_generation_normal`: no threshold is crossed, so 0 queries is correct and the time is a pure comparison. `alert_generation_abnormal`: alerts are created inside a rolled-back transaction with the e-mail send stubbed — **SMTP latency is not included**, although in production the send is synchronous inside the API request.
- Operations differ in nature; a pooled average across them is meaningless and is deliberately not reported.


## C. Real Production Usage Stats

No `PerformanceLog` entries found — this means the `benchmark_view` decorator (in `farm/services/benchmarking.py`) hasn't been applied to live views yet, or the app hasn't received real traffic. Section B above (controlled benchmark) is the primary evidence for the paper in the meantime. To populate this section: apply `@benchmark_view` to key view functions and let the app run under normal/real usage for a while, then re-run this command.

## Notes for the paper

- Section B gives controlled, reproducible latency figures suitable for a 'Performance Testing' subsection (point #16) — response time, P95/P99 tail latency, and per-operation memory/DB-query cost.
- Section C (if populated) gives real-world evidence of production behavior, strengthening the benchmarking module claim (point #11).
