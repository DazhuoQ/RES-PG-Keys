"""Collect the result files of a question into one compact file.

Usage: python -m experiments.collect RESULTS OUT.json.gz

Each row: ds, t, m (method), status, time (s), cost (None unless a valid
intervention was returned), valid, edits (operations per variable type).
"""
import glob
import gzip
import json
import sys


def main(results, out):
    rows = []
    for f in sorted(glob.glob(f"{results}/*/*.jsonl")):
        for line in open(f):
            r = json.loads(line)
            st = r.get("stats") or {}
            rows.append(dict(ds=r["dataset"], t=r["target"], m=r["method"], status=r["status"], time=r.get("time"),
                             cost=r.get("cost") if r.get("cost") != float("inf") else None, valid=r.get("valid"),
                             edits=json.loads(st.get("edits_by_type", "{}"))))
    with gzip.open(out, "wt") as f:
        json.dump(rows, f)
    print(len(rows), "rows")


def load(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


if __name__ == "__main__":
    main(*sys.argv[1:3])
