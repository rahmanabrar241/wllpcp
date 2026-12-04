"""Command-line ingest / replay (documented in README).
  python -m app.cli reset                 # load Data_Pack/samples + generated history
  python -m app.cli scenario B            # replay a scenario bundle (A-E)
  python -m app.cli invalid               # run samples/invalid_ingest.csv (all rows must be rejected)
  python -m app.cli holdout               # apply holdout_injection.csv (self-test)
  python -m app.cli queue                 # print the ranked queue
"""
import sys

from . import ingest, service
from .config import DATA_PACK


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "queue"
    if cmd == "reset":
        for r in ingest.load_baseline():
            print(r["kind"], r["source"], "accepted", r["accepted"], "rejected", r["rejected"])
    elif cmd == "scenario":
        res = ingest.replay_scenario(argv[2])
        for r in res["results"]:
            print(r["kind"], "accepted", r["accepted"], "rejected", r["rejected"])
        print("rank changes:", res["rank_changes"])
    elif cmd == "invalid":
        r = ingest.ingest_csv_file("dma_metrics", DATA_PACK / "samples" / "invalid_ingest.csv", "samples/invalid_ingest.csv")
        print("accepted", r["accepted"], "rejected", r["rejected"])
        for x in r["rejections"]:
            print("  row", x["row_num"], "->", "; ".join(x["errors"]))
    elif cmd == "holdout":
        print(ingest.apply_holdout())
    service.bump()
    q = service.compute_queue(store=False)
    print(f"\nas_of {q['as_of']}  mode={q['mode']}  ingest={q['global_ingest_status']}")
    print(f"{'#':>2} {'DMA':12} {'prio':>5} {'conf':>5} rev deg  headline -> next step")
    for i in q["items"]:
        print(f"{i['rank']:>2} {i['dma_id']:12} {i['priority']:5.1f} {i['confidence']:5.2f} "
              f"{'Y' if i['review_required'] else '-':>3} {'Y' if i['degraded'] else '-':>3}  "
              f"{i['headline']} -> {i['next_step_code']} {('['+i['suggested_crew']+']') if i.get('suggested_crew') else ''}")


if __name__ == "__main__":
    main(sys.argv)
