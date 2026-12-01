"""Q1 (Section 5.2, Figures 4 and 5): error rate of the naive methods as the
key coverage grows.

  build DATA        settings (needs the Neo4j copies): vertex deletion on
                    WWC, SO (one alternative per answer), FinCEN, and ILPG
                    (rule on every law); officer deletion on ICIJ; then six
                    coverage levels of each, <ds>@cov0 ... <ds>@cov100
  jobs DATA JOBS    GF, RES, RES-Repair, and HiGHS on the simple cone on
                    every target of every level (30-minute limit)

Usage: python -m experiments.q1_effectiveness build DATA
       python -m experiments.q1_effectiveness jobs DATA JOBS
"""
import os
import sys

from . import settings as S

DATASETS = ["wwc_squad@vdel", "so_acc@alt1@vdel", "fincen_ben@vdel", "ilpg_sw6@vdel", "icij_dir@capinf"]
LEVELS = [0, 20, 40, 60, 80, 100]
METHODS = ["GF", "RES", "RES-Repair", "HiGHS-simple-cone"]
LIMIT = 1800


def build(data):
    if not os.path.exists(f"{data}/base_so_acc@alt1.pkl"):
        b, tg = S.load(data, "so_acc")
        S.save(data, "so_acc@alt1", *S.alternatives_kept(b, tg, "so_acc", 1))
    for ds in ["wwc_squad", "so_acc@alt1", "fincen_ben", "ilpg_sw6"]:
        if not os.path.exists(f"{data}/base_{ds}@vdel.pkl"):
            S.save(data, f"{ds}@vdel", *S.vertex_deletion(*S.load(data, ds), ds))
    if not os.path.exists(f"{data}/base_icij_dir@capinf.pkl"):
        build_icij_officers(data)
    for ds in DATASETS:
        b, tg = S.load(data, ds)
        for p in LEVELS:
            S.save(data, f"{ds}@cov{p}", S.coverage(b, ds, p), tg)
        print(ds, "levels", LEVELS, flush=True)


def build_icij_officers(data):
    """ICIJ with officer deletion (icij_dir_p1, also used by Q5) and its
    setting with every officer deletable (icij_dir@capinf)."""
    import pickle
    facts = S.icij_facts()
    pickle.dump(facts, open(f"{data}/icij_facts.pkl", "wb"), protocol=5)
    b, tg = S.officer_deletion(*S.load(data, "icij_dir"), facts)
    S.save(data, "icij_dir_p1", b, tg)
    S.save(data, "icij_dir@capinf", *S.officer_cap(b, tg, None))


def jobs(data, path):
    lines = []
    for ds in DATASETS:
        n = len(S.load(data, ds)[1])
        lines += [(f"{ds}@cov{p}", t, m, LIMIT) for p in LEVELS for t in range(n) for m in METHODS]
    S.jobs(lines, path)


if __name__ == "__main__":
    {"build": build, "jobs": jobs}[sys.argv[1]](*sys.argv[2:])
