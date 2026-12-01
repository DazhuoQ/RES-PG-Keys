"""Q3 (Section 5.4, Figure 8): time as the graph grows around fixed targets.

For ILPG (rule on the two latest legislatures) and ICIJ, 24 targets spread
over the templates (round-robin in a seeded order among the targets GF
solves whose cone has at most 1/32 of the graph's editable edges), and
nested subsets of 1/32, 1/16, ..., 1/2 of the graph around each target
(<ds>@sz<F>t<t>); F = 1 is the whole graph. The cone of a target is the
same in every subset.

  build RUNS DATA OUT       select the targets from Q2's collected runs,
                            build the subsets, and write the selection and
                            their structure rows to OUT (JSON)
  jobs DATA OUT JOBS        GF and the three solvers (two-hour limit)

Usage: python -m experiments.q3_scalability build RUNS DATA OUT
       python -m experiments.q3_scalability jobs DATA OUT JOBS
"""
import collections
import json
import random
import sys

from respg import loader

from . import settings as S

DATASETS = ["ilpg_sw2", "icij_dir"]
FS = [32, 16, 8, 4, 2, 1]
METHODS = ["GF", "HiGHS", "SCIP", "CP-SAT"]
LIMIT = 7200
N = 24


def select(runs, data):
    """Per dataset, 24 targets round-robin over the templates (seeded) among
    those GF solves whose cone has at most 1/32 of the graph's editable edges."""
    from .collect import load
    opt = {(r["ds"], r["t"]) for r in load(runs) if r["m"] == "GF" and r["status"] == "optimal"}
    sel = {}
    for ds in DATASETS:
        tg = loader.load_targets(ds, data)
        B = loader.load_base(ds, data)
        ok = []
        for t in range(len(tg)):
            if (ds, t) in opt:
                s = S.structure(B, tg[t])
                if s["cone_editable"] * 32 <= s["graph"]:
                    ok.append(t)
        by = collections.defaultdict(list)
        for t in ok:
            by[tg[t]["template"]].append(t)
        rnd = random.Random(f"scale-{ds}")
        for v in by.values():
            rnd.shuffle(v)
        pick = []
        while len(pick) < N and any(by.values()):
            for k in sorted(by):
                if by[k] and len(pick) < N:
                    pick.append(by[k].pop())
        sel[ds] = sorted(pick)
    return sel


def build(runs, data, out):
    rows = select(runs, data)
    for ds in DATASETS:
        b, tg = S.load(data, ds)
        for t in rows[ds]:
            for F in FS:
                nb = b if F == 1 else S.nested_subset(b, tg[t], ds, F)
                name = f"{ds}@sz{F}t{t}"
                S.save(data, name, nb, [tg[t]])
                s = S.structure(loader.load_base(name, data), tg[t])
                rows[f"{name}|0"] = dict(ds=name, t=0, **s)
                print(name, "graph", s["graph"], "cone", s["cone_editable"], flush=True)
    json.dump(rows, open(out, "w"))


def jobs(data, out, path):
    sel = json.load(open(out))
    S.jobs([(f"{ds}@sz{F}t{t}", 0, m, LIMIT) for ds in DATASETS for t in sel[ds] for F in FS for m in METHODS], path)


if __name__ == "__main__":
    {"build": build, "jobs": jobs}[sys.argv[1]](*sys.argv[2:])
