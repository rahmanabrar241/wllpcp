"""Load test for the prioritisation API (GET /queue) and DMA detail.
Ramps concurrency 1 / 10 / 25 / 50 for N seconds each, reports throughput, p50/p95/p99 latency and error rate,
and writes docs/load_test_results.md.
  python loadtest/load_test.py --url http://localhost:8000 --seconds 20"""
import argparse
import statistics
import threading
import time
from pathlib import Path

import requests

PATHS = ["/queue", "/queue", "/queue", "/dma/DMA-GUL-014", "/health"]  # 60% queue, 20% detail, 20% health


def worker(url, stop, lat, errs, idx):
    s = requests.Session()
    i = idx
    while not stop.is_set():
        p = PATHS[i % len(PATHS)]
        i += 1
        t0 = time.perf_counter()
        try:
            r = s.get(url + p, timeout=10)
            ok = r.status_code == 200
        except requests.RequestException:
            ok = False
        lat.append((p, (time.perf_counter() - t0) * 1000, ok))
        if not ok:
            errs.append(p)


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else 0.0


def run(url, conc, seconds):
    stop, lat, errs = threading.Event(), [], []
    ths = [threading.Thread(target=worker, args=(url, stop, lat, errs, k)) for k in range(conc)]
    for t in ths:
        t.start()
    time.sleep(seconds)
    stop.set()
    for t in ths:
        t.join()
    q = [x[1] for x in lat if x[0] == "/queue"]
    allv = [x[1] for x in lat]
    return {"concurrency": conc, "requests": len(lat), "rps": len(lat) / seconds,
            "errors": len(errs), "error_rate": len(errs) / max(1, len(lat)),
            "p50": pct(allv, 0.5), "p95": pct(allv, 0.95), "p99": pct(allv, 0.99),
            "queue_p50": pct(q, 0.5), "queue_p95": pct(q, 0.95), "mean": statistics.mean(allv) if allv else 0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--levels", default="1,10,25,50")
    a = ap.parse_args()
    requests.get(a.url + "/queue", timeout=30)  # warm cache
    res = []
    for c in map(int, a.levels.split(",")):
        r = run(a.url, c, a.seconds)
        res.append(r)
        print(f"c={c:3d} req={r['requests']:6d} rps={r['rps']:7.1f} p50={r['p50']:7.1f}ms p95={r['p95']:7.1f}ms "
              f"p99={r['p99']:7.1f}ms errors={r['errors']} ({r['error_rate']:.2%})")
    md = ["# Load test results", "",
          f"- Target: `{a.url}` (single API container / process, SQLite, CPU only)",
          f"- Mix: 60% `GET /queue` (prioritisation API), 20% `GET /dma/DMA-GUL-014`, 20% `GET /health`",
          f"- {a.seconds} s per concurrency level, closed-loop threads (each sends the next request on response)",
          "- Queue results are cached per data version; any ingest/case change invalidates the cache and the "
          "next request recomputes all roles + fusion.", "",
          "| concurrency | requests | req/s | p50 ms | p95 ms | p99 ms | /queue p95 ms | errors | error rate |",
          "|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        md.append(f"| {r['concurrency']} | {r['requests']} | {r['rps']:.1f} | {r['p50']:.1f} | {r['p95']:.1f} | "
                  f"{r['p99']:.1f} | {r['queue_p95']:.1f} | {r['errors']} | {r['error_rate']:.2%} |")
    out = Path(__file__).resolve().parent.parent / "docs" / "load_test_results.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"written {out}")


if __name__ == "__main__":
    main()
