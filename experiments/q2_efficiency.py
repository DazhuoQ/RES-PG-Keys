"""Q2 (Section 5.3, Figures 6 and 7): time as the witness share and the key
amplification grow.

Figure 6 runs every target of five fixed graphs. Figure 7 fixes 24 targets
per dataset and varies how far the keys reach: on WWC and FinCEN, each
object near the target keeps at most 1, 2, 3, 4, 6, or all alternatives; on
SO, 0-100% of the answers near the target keep all their alternatives and
the others one; on ILPG, the article-number rule covers more legislatures
(ilpg_sw0 .. ilpg_sw5); on ICIJ, an officer near the target may be deleted
if it directs at most 10, 20, 50, 100, or 300 companies, or any number.
Targets of Figure 7: on WWC and FinCEN, the 24 with the largest cones
among those GF solves at every level; on SO, ILPG, and ICIJ, 24 taken
round-robin over the templates (seeded) among those GF solves at every
level of the same knob applied to the whole graph.

  build DATA                SO and ICIJ global levels (needs Q1's build for
                            ICIJ) and the WWC and FinCEN levels of Figure 7
                            for every target
  gf-jobs DATA JOBS         GF on the Figure 6 graphs, the global levels,
                            and the WWC and FinCEN levels (for the selection)
  select RUNS DATA OUT      choose the targets of Figures 6 and 7 (JSON),
                            from the collected GF runs (experiments.collect)
  build-local DATA SEL      the SO and ICIJ levels of Figure 7
  structure DATA SEL OUT    editable edges of graph, target, and cone (JSON)
  jobs DATA SEL JOBS        the timed runs: the solvers on the targets of
                            Figure 6; GF and the solvers on Figure 7

Usage: python -m experiments.q2_efficiency <command> ...
"""
import collections
import json
import os
import random
import sys

from respg import loader

from . import settings as S

FIG6 = ["wwc_squad", "so_acc@alt1", "fincen_ben", "ilpg_sw2", "icij_dir"]
# the knob applied to the whole graph, used to select the targets
GLOBAL = {"SO": ["so_acc@alt1", "so_acc@alt2", "so_acc@altall"],
          "ILPG": [f"ilpg_sw{s}" for s in range(6)],
          "ICIJ": [f"icij_dir@cap{d}" for d in ("0", "2", "5", "20", "100", "inf")]}
# the levels of Figure 7: (base dataset, local level names); ILPG uses ilpg_sw0..5
LOCAL = {"WWC": ("wwc_squad", "loc", ["1", "2", "3", "4", "6", "all"]),
         "FinCEN": ("fincen_ben", "loc", ["1", "2", "3", "4", "6", "all"]),
         "SO": ("so_acc", "loc", ["1", "1f20", "1f40", "1f60", "1f80", "all"]),
         "ICIJ": ("icij_dir@capinf", "lcap", ["10", "20", "50", "100", "300", "inf"])}
SOLVERS = ["HiGHS", "SCIP", "CP-SAT"]
LIMIT = 1800
N = 24


def level_datasets(fam, t):
    """(dataset, target) of each level of Figure 7 for target t."""
    if fam == "ILPG":
        return [(ds, t) for ds in GLOBAL["ILPG"]]
    ds, kind, ks = LOCAL[fam]
    return [(f"{ds.split('@')[0]}@{kind}{k}t{t}", 0) for k in ks]


def build(data):
    b, tg = S.load(data, "so_acc")
    for k in (1, 2):
        if not os.path.exists(f"{data}/base_so_acc@alt{k}.pkl"):
            S.save(data, f"so_acc@alt{k}", *S.alternatives_kept(b, tg, "so_acc", k))
    S.save(data, "so_acc@altall", b, tg)
    b, tg = S.load(data, "icij_dir_p1")
    for D in (0, 2, 5, 20, 100):
        S.save(data, f"icij_dir@cap{D}", *S.officer_cap(b, tg, D))
    for fam in ("WWC", "FinCEN"):
        build_local(data, None, fam)


def build_local(data, selp, *fams):
    """Local levels of Figure 7: for the selected targets of SO and ICIJ, or
    for every target of the families given (WWC and FinCEN, by build)."""
    sel = json.load(open(selp))["B"] if selp else {}
    for fam in fams or ("SO", "ICIJ"):
        ds, kind, ks = LOCAL[fam]
        b, tg = S.load(data, ds)
        name = ds.split("@")[0]
        for t in sel.get(fam, range(len(tg))):
            for k in ks:
                if kind == "loc":
                    nb, ntg = S.local_alternatives(b, tg[t], ds, t, k)
                else:
                    nb, ntg = S.local_officer_cap(b, tg[t], k)
                S.save(data, f"{name}@{kind}{k}t{t}", nb, ntg)
        print(fam, "levels", ks, flush=True)


def gf_jobs(data, path):
    dss = list(dict.fromkeys(FIG6 + [d for v in GLOBAL.values() for d in v]))
    lines = [(ds, t, "GF", LIMIT) for ds in dss for t in range(len(S.load(data, ds)[1]))]
    for fam in ("WWC", "FinCEN"):
        lines += [(d, x, "GF", LIMIT) for t in range(len(S.load(data, LOCAL[fam][0])[1]))
                  for d, x in level_datasets(fam, t)]
    S.jobs(lines, path)


def select(runs, data, out):
    """Figure 6: every target that GF solves (optimal). Figure 7: see above."""
    from .collect import load
    st = {(r["ds"], r["t"]): r["status"] for r in load(runs) if r["m"] == "GF"}
    status = lambda ds, t: st.get((ds, t))
    sel = {"A": {}, "B": {}}
    for ds in FIG6:
        n = len(S.load(data, ds)[1])
        sel["A"][ds] = [t for t in range(n) if status(ds, t) == "optimal"]
    for fam in ("WWC", "FinCEN"):
        ds = LOCAL[fam][0]
        B, tg = loader.load_base(ds, data), loader.load_targets(ds, data)
        ok = [t for t in range(len(tg)) if all(status(d, x) == "optimal" for d, x in level_datasets(fam, t))]
        cone = {t: S.structure(B, tg[t])["cone"] for t in ok}
        sel["B"][fam] = sorted(sorted(ok, key=lambda t: (cone[t], t), reverse=True)[:N])
    for fam, dss in GLOBAL.items():
        tg = S.load(data, dss[0])[1]
        by = collections.defaultdict(list)
        for t in range(len(tg)):
            if all(status(d, t) == "optimal" for d in dss):
                by[tg[t]["template"]].append(t)
        rnd = random.Random(f"figB-{fam}")
        for v in by.values():
            rnd.shuffle(v)
        pick = []
        while len(pick) < N and any(by.values()):
            for k in sorted(by):
                if by[k] and len(pick) < N:
                    pick.append(by[k].pop())
        sel["B"][fam] = sorted(pick)
    json.dump(sel, open(out, "w"), indent=1)
    print({k: len(v) for k, v in sel["A"].items()}, {k: len(v) for k, v in sel["B"].items()})


def structure(data, selp, out):
    sel = json.load(open(selp))
    todo = [(ds, t) for ds, ts in sel["A"].items() for t in ts]
    todo += [x for fam, ts in sel["B"].items() for t in ts for x in level_datasets(fam, t)]
    rows, bases = {}, {}
    for ds, t in todo:
        if ds not in bases:
            bases = {ds: (loader.load_base(ds, data), loader.load_targets(ds, data))}
        B, tg = bases[ds]
        rows[f"{ds}|{t}"] = dict(ds=ds, t=t, **S.structure(B, tg[t]))
    json.dump(rows, open(out, "w"))
    print(len(rows), "rows")


def jobs(data, selp, path):
    sel = json.load(open(selp))
    lines = [(ds, t, m, LIMIT) for ds, ts in sel["A"].items() for t in ts for m in SOLVERS]
    for fam, ts in sel["B"].items():
        for t in ts:
            lines += [(d, x, m, LIMIT) for d, x in level_datasets(fam, t) for m in ["GF"] + SOLVERS]
    S.jobs(list(dict.fromkeys(lines)), path)


if __name__ == "__main__":
    cmd = sys.argv[1]
    {"build": build, "gf-jobs": gf_jobs, "select": select, "build-local": build_local,
     "structure": structure, "jobs": jobs}[cmd](*sys.argv[2:])
