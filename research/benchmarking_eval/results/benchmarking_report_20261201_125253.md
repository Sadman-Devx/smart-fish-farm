# Performance Benchmarking Report

**Run date:** 2026-12-01 12:54

**System:** {'cpu_model': 'Intel64 Family 6 Model 142 Stepping 10, GenuineIntel', 'cpu_cores_logical': 8, 'cpu_cores_physical': 4, 'cpu_freq_mhz': 1696.0, 'gpu': 'none used (all models run on CPU)', 'total_ram_gb': 7.85, 'available_ram_gb': 1.4, 'ram_usage_pct': 82.2, 'python_process_mb': 139.77, 'platform': 'Windows (11)', 'python_version': '3.14.5', 'django_version': '5.2', 'scikit_learn_version': '1.8.0', 'numpy_version': '2.4.4', 'db_backend': 'postgresql', 'benchmark_at': '2026-12-01T18:52:53.678935'}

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
| ml_prediction_warm | 30/30 | 6.102 ± 0.280 | 0.105 | 6.103 | 6.235 | 6.991 | 5.323–7.297 | 4 | 0.0 |
| ml_prediction_cold | 5/5 | 2669.465 ± 136.127 | 169.024 | 2574.801 | 2832.959 | 2841.400 | 2565.757–2843.510 | 8 | 1.832 |
| feed_calculation | 30/30 | 8.694 ± 0.324 | 0.121 | 8.729 | 9.002 | 9.117 | 7.340–9.159 | 6 | 0.0 |
| alert_generation_normal | 30/30 | 0.275 ± 0.028 | 0.011 | 0.275 | 0.317 | 0.329 | 0.199–0.332 | 0 | 0.0 |
| alert_generation_abnormal | 30/30 | 10.239 ± 2.693 | 1.006 | 9.417 | 15.083 | 20.336 | 7.671–21.298 | 8 | 0.0 |
| db_queries | 30/30 | 12.593 ± 1.320 | 0.493 | 12.459 | 15.696 | 15.813 | 10.320–15.823 | 7 | 0.0 |
| api_serialization | 30/30 | 5.862 ± 1.665 | 0.622 | 5.452 | 7.677 | 11.904 | 4.399–13.527 | 3 | 0.0 |

Interpretation notes:

- `ml_prediction_warm` = model served from the 5-minute in-process cache; `ml_prediction_cold` includes training + cross-validation of all candidates.
- `alert_generation_normal`: no threshold is crossed, so 0 queries is correct and the time is a pure comparison. `alert_generation_abnormal`: alerts are created inside a rolled-back transaction with the e-mail send stubbed — **SMTP latency is not included**, although in production the send is synchronous inside the API request.
- Operations differ in nature; a pooled average across them is meaningless and is deliberately not reported.


## C. Real Production Usage Stats

No `PerformanceLog` entries found — this means the `benchmark_view` decorator (in `farm/services/benchmarking.py`) hasn't been applied to live views yet, or the app hasn't received real traffic. Section B above (controlled benchmark) is the primary evidence for the paper in the meantime. To populate this section: apply `@benchmark_view` to key view functions and let the app run under normal/real usage for a while, then re-run this command.

## Notes for the paper

- Section B gives controlled, reproducible latency figures suitable for a 'Performance Testing' subsection (point #16) — response time, P95/P99 tail latency, and per-operation memory/DB-query cost.
- Section C (if populated) gives real-world evidence of production behavior, strengthening the benchmarking module claim (point #11).
