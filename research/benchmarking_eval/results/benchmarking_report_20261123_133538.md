# Performance Benchmarking Report

**Run date:** 2026-11-23 13:37

**System:** {'cpu_model': 'Intel64 Family 6 Model 142 Stepping 10, GenuineIntel', 'cpu_cores_logical': 8, 'cpu_cores_physical': 4, 'cpu_freq_mhz': 1496.0, 'gpu': 'none used (all models run on CPU)', 'total_ram_gb': 7.85, 'available_ram_gb': 0.93, 'ram_usage_pct': 88.2, 'python_process_mb': 139.37, 'platform': 'Windows (11)', 'python_version': '3.14.5', 'django_version': '5.2', 'scikit_learn_version': '1.8.0', 'numpy_version': '2.4.4', 'db_backend': 'postgresql', 'benchmark_at': '2026-11-23T19:35:38.839608'}

## A. Experimental setup

| Item | Value |
|---|---|
| cpu_model | Intel64 Family 6 Model 142 Stepping 10, GenuineIntel |
| cpu_cores_physical | 4 |
| cpu_cores_logical | 8 |
| cpu_freq_mhz | 1496.0 |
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
| ml_prediction_warm | 30/30 | 9.026 ± 1.400 | 0.523 | 8.836 | 10.607 | 13.743 | 7.080–15.005 | 4 | 0.0 |
| ml_prediction_cold | 5/5 | 6884.209 ± 1970.387 | 2446.558 | 7241.631 | 9076.612 | 9276.596 | 4737.231–9326.592 | 8 | 1.66 |
| feed_calculation | 30/30 | 34.179 ± 65.726 | 24.542 | 17.405 | 82.813 | 292.412 | 12.334–368.336 | 6 | -0.105 |
| alert_generation_normal | 30/30 | 0.501 ± 0.181 | 0.068 | 0.453 | 0.810 | 0.865 | 0.278–0.885 | 0 | 0.0 |
| alert_generation_abnormal | 30/30 | 23.527 ± 14.684 | 5.483 | 18.706 | 52.791 | 67.167 | 10.898–71.116 | 8 | -0.236 |
| db_queries | 30/30 | 23.655 ± 9.368 | 3.498 | 21.312 | 41.843 | 54.849 | 13.863–58.526 | 7 | -0.038 |
| api_serialization | 30/30 | 7.067 ± 1.791 | 0.669 | 6.695 | 10.764 | 11.878 | 5.138–12.226 | 3 | 0.0 |

Interpretation notes:

- `ml_prediction_warm` = model served from the 5-minute in-process cache; `ml_prediction_cold` includes training + cross-validation of all candidates.
- `alert_generation_normal`: no threshold is crossed, so 0 queries is correct and the time is a pure comparison. `alert_generation_abnormal`: alerts are created inside a rolled-back transaction with the e-mail send stubbed — **SMTP latency is not included**, although in production the send is synchronous inside the API request.
- Operations differ in nature; a pooled average across them is meaningless and is deliberately not reported.


## C. Real Production Usage Stats

No `PerformanceLog` entries found — this means the `benchmark_view` decorator (in `farm/services/benchmarking.py`) hasn't been applied to live views yet, or the app hasn't received real traffic. Section B above (controlled benchmark) is the primary evidence for the paper in the meantime. To populate this section: apply `@benchmark_view` to key view functions and let the app run under normal/real usage for a while, then re-run this command.

## Notes for the paper

- Section B gives controlled, reproducible latency figures suitable for a 'Performance Testing' subsection (point #16) — response time, P95/P99 tail latency, and per-operation memory/DB-query cost.
- Section C (if populated) gives real-world evidence of production behavior, strengthening the benchmarking module claim (point #11).
