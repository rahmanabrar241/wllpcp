"""Prometheus metrics (exposed at /metrics)."""
from prometheus_client import Counter, Gauge, Histogram

HTTP_REQ = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
HTTP_LAT = Histogram("http_request_seconds", "HTTP latency", ["path"],
                     buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))
INGEST_ROWS = Counter("ingest_rows_total", "Ingested rows", ["kind", "result"])
FUSION_RUNS = Counter("fusion_runs_total", "Queue computations", ["mode"])
FUSION_LAT = Histogram("fusion_seconds", "Queue computation time")
ROLE_FAIL = Counter("role_failures_total", "Role failures or disabled roles", ["role"])
CASE_TRANS = Counter("case_transitions_total", "Case transitions", ["to_status"])
DEGRADED_DMAS = Gauge("degraded_dmas", "DMAs in degraded mode")
REVIEW_DMAS = Gauge("review_required_dmas", "DMAs needing human review")
