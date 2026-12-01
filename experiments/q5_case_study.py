"""Q5 (Section 5.6, Figure 9): the ICIJ case study.

The policy of icij_dir_p2 (settings.extended_icij) may delete directorships,
officers, and jurisdictions, relabel an officer to Intermediary, and
reinstate a former directorship; its keys: a company with a director keeps
an Officer director (K3), and every company keeps its jurisdiction (K6).
icij_dir_p2d is the same without relabeling an officer, for deletions only.

  build DATA            icij_dir_p2 and icij_dir_p2d (needs Q1's build)
  jobs DATA JOBS        GF, RES, and RES-Repair on every target of
                        icij_dir_p2; deletions only on icij_dir_p2d
  summary RUNS          the counts behind the text of Section 5.6, from the
                        collected runs (experiments/collect.py)
  detail DATA T         the operations of GF and RES on target T, in terms
                        of the graph (officers, companies, jurisdictions)

Usage: python -m experiments.q5_case_study <command> ...
"""
import collections
import pickle
import sys

from respg import loader, methods

from . import settings as S

LIMIT = 1800


def build(data):
    facts = pickle.load(open(f"{data}/icij_facts.pkl", "rb"))
    p2, p2d, tg = S.extended_icij(*S.load(data, "icij_dir_p1"), facts)
    S.save(data, "icij_dir_p2", p2, tg)
    S.save(data, "icij_dir_p2d", p2d, tg)


def jobs(data, path):
    n = len(S.load(data, "icij_dir_p2")[1])
    S.jobs([("icij_dir_p2", t, m, LIMIT) for t in range(n) for m in ("GF", "RES", "RES-Repair")] +
           [("icij_dir_p2d", t, "HiGHS-deletions-only", LIMIT) for t in range(n)], path)


def summary(runs):
    """Counts behind the text of Section 5.6, from collected runs."""
    from .collect import load
    R = {(r["ds"], r["t"], r["m"]): r for r in load(runs)}
    out = collections.Counter()
    for t in sorted(t for (ds, t, m) in R if ds == "icij_dir_p2" and m == "GF"):
        gf, res, rep = (R[("icij_dir_p2", t, m)] for m in ("GF", "RES", "RES-Repair"))
        dl = R.get(("icij_dir_p2d", t, "HiGHS-deletions-only"))
        out["targets"] += 1
        if gf["status"] == "infeasible":
            out["no intervention"] += 1
            out["  of which RES reports one"] += res["status"] == "optimal"
            continue
        out["RES breaks a key"] += not res["valid"]
        out["RES-Repair fails"] += rep["status"] != "optimal" or not rep["valid"]
        out["RES costs less than the optimum"] += res["status"] == "optimal" and res["cost"] < gf["cost"]
        out["optimum deletes a jurisdiction"] += gf["edits"].get("JUR_EXISTS", 0) > 0
        out["optimum relabels an officer"] += gf["edits"].get("OFFICER_LABEL", 0) > 0
        out["optimum reinstates a former director"] += gf["edits"].get("CAND_DIRECTOR", 0) > 0
        if dl:
            out["deletions only: no intervention"] += dl["status"] == "infeasible"
            out["deletions only: costs more"] += dl["status"] == "optimal" and dl["cost"] > gf["cost"]
    for k, v in out.items():
        print(f"{k}: {v}")


def detail(data, t):
    """GF's and RES's operations on target t, translated back to the graph."""
    facts = pickle.load(open(f"{data}/icij_facts.pkl", "rb"))
    B, T = loader.load_base("icij_dir_p2", data), loader.load_targets("icij_dir_p2", data)
    t = int(t)
    inst = loader.with_target(B, T[t])
    names = {i: n for n, i in B.eid.items()}
    print("target", t, T[t]["template"], T[t]["binding"], "witnesses", T[t]["n_total"])
    for m in ("GF", "RES"):
        r = methods.run(m, inst, LIMIT)
        print(m, r["status"], "cost", r["cost"], "valid", r["valid"], r.get("why") or "")
        if r["z"] is None:
            continue
        for i, n in sorted(names.items()):
            if r["z"][i] == inst.z0[i]:
                continue
            if n.startswith("off|"):
                print("  delete officer", n[4:])
            elif n.startswith("lab|"):
                print("  relabel officer", n[4:], "to Intermediary")
            elif n.startswith("jur|"):
                print("  delete the jurisdiction of company", n[4:])
            elif n in facts["dir"]:
                o, a, ty = facts["dir"][n]
                print("  delete directorship" if ty == "DIRECTOR" else "  reinstate former directorship", o, "->", a)


if __name__ == "__main__":
    {"build": build, "jobs": jobs, "summary": summary, "detail": detail}[sys.argv[1]](*sys.argv[2:])
