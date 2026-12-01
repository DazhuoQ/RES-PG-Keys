"""The methods of Section 5 behind one interface: run(method, inst, time_limit).

Exact methods
  GF                   Algorithm 1 (all components, truncated cones)
  GF-base, GF+<c>      the ablation of Table 3: GF-base adds the components
                       of ABLATION cumulatively, up to and including <c>
  HiGHS, SCIP, CP-SAT  the complete integer program (respg/ilp.py) on the
                       whole instance; CP-SAT with 8 workers
Naive methods (Q1)
  RES                  resilience that ignores the keys: fewest deletions
                       of present editable edges that hit every witness
  RES-Repair           RES, then the cheapest operations that restore the
                       keys while keeping its deletions
  HiGHS-simple-cone    HiGHS restricted to the simple cone, the edges of
                       existing witnesses and keys (no alternative edge)
Case study (Q5)
  HiGHS-deletions-only the optimum with deletions only: every absent edge
                       stays absent; HiGHS on the target cone of that
                       restricted instance (exact by Lemma 4.1)

Each run returns {"status", "z", "cost", "time", "stats", "valid", "why"};
"time" covers the method only (loading the instance, exporting it to the
native arrays, and computing the simple cone or the deletions-only cone
are not timed), and "valid" comes from the independent validator.
"""
import copy
import math
import time

from . import ilp, validate
from .cone import target_cone
from .lazyz import LazyZ, materialize
from .milp import Model

ABLATION = ["cone", "filtering", "coarsening", "incremental", "lazy-rows", "witness-classes", "decomposition"]
_NATIVE_FLAG = {"lazy-rows": "lazy", "witness-classes": "witness_classes"}
METHODS = (["GF", "GF-base"] + [f"GF+{c}" for c in ABLATION] + ["HiGHS", "SCIP", "CP-SAT"] +
           ["RES", "RES-Repair", "HiGHS-simple-cone", "HiGHS-deletions-only"])

# GF switches to witness generation (Lemma C.6) when the groups left
# without a candidate set have at least WIDE_GEN_MIN edges in total, or when
# any such group is left and the cone has at most WIDE_GEN_CONE edges
WIDE_GEN_MIN = 5000
WIDE_GEN_CONE = 100


def _flags(method):
    """Native core switches of GF and of the ablation variants."""
    on = len(ABLATION) if method == "GF" else (ABLATION.index(method[3:]) + 1 if method.startswith("GF+") else 0)
    return {_NATIVE_FLAG.get(c, c): i < on for i, c in enumerate(ABLATION)}


def alive(inst, z):
    """Witnesses all of whose edges are present under z."""
    return [w for w, s in enumerate(inst.witnesses) if all(z[e] for e in s)]


def _alive_np(X, z):
    """alive() on the native witness arrays (z a LazyZ, or None for the
    current graph)."""
    import numpy as np
    w_e, w_p = X["w_e"], X["w_p"]
    if X["W"] == 0:
        return np.zeros(0, np.int64)
    vals = X["z0"][w_e]
    ch = getattr(z, "ch", None)
    if ch:
        keys = np.fromiter(ch.keys(), np.int64, count=len(ch))
        new = np.fromiter(ch.values(), np.int8, count=len(ch))
        order = np.argsort(keys)
        keys, new = keys[order], new[order]
        pos = np.searchsorted(keys, w_e)
        pos[pos >= len(keys)] = 0
        hit = keys[pos] == w_e
        vals = vals.copy()
        vals[hit] = new[pos[hit]]
    lens = np.diff(w_p)
    nz = lens > 0
    mins = np.ones(X["W"], np.int8)
    mins[nz] = np.minimum.reduceat(vals, w_p[:-1][nz])
    return np.flatnonzero(mins == 1)


def _gf_generate(inst, flags, time_limit, max_rounds=8):
    """GF with witness generation: enforce the witnesses present in the
    current graph, add every witness the solution makes present, repeat. A
    solution that makes no witness present is optimal, as its cost is
    optimal for a subset of the witnesses; after max_rounds all are added.
    Every witness still blocks alternatives in the core."""
    import numpy as np
    from . import gf
    t0 = time.perf_counter()
    X = gf.prepare(inst)
    mask = np.zeros(X["W"], np.int8)
    mask[_alive_np(X, None)] = 1
    st = {"gen_rounds": 0}
    r = None
    for k in range(max_rounds + 1):
        st["gen_rounds"] = k + 1
        if k == max_rounds:
            mask[:] = 1
        st["gen_witnesses"] = int(mask.sum())
        left = time_limit - (time.perf_counter() - t0)
        r = gf.run(inst, time_limit=max(left, 0.01), wmask=mask, **flags)
        if r["z"] is None or st["gen_witnesses"] == X["W"]:
            break
        alive_now = _alive_np(X, r["z"])
        new = alive_now[mask[alive_now] == 0]
        if len(new) == 0:
            break
        mask[new] = 1
    r["stats"] = dict(r.get("stats", {}), **st)
    return r


def _gf(inst, method, time_limit, t0):
    from . import gf
    flags = _flags(method)
    if method != "GF":
        return gf.run(inst, time_limit=time_limit, **flags)
    flags["lazy_price"] = True              # truncated cones
    # Groups too wide for a candidate set left after the search: enforce
    # the current witnesses first (witness generation), which keeps such
    # groups narrow, if they have many edges in total or the cone is small.
    # A count, not a time, so the path does not depend on the machine.
    r = gf.run(inst, time_limit=time_limit, stop_if_wide=WIDE_GEN_MIN, stop_if_small=WIDE_GEN_CONE, **flags)
    if r["status"] == "wide":
        st0 = r["stats"]
        # one round on the present witnesses; if its solution makes others
        # present, all witnesses at once
        r = _gf_generate(inst, flags, time_limit - (time.perf_counter() - t0), max_rounds=1)
        r["stats"] = dict(r["stats"], wide_first=1, t_first=st0.get("t_core"))
    return r


def _ilp_result(z, cost, st):
    status = "optimal" if z is not None else ("infeasible" if cost == math.inf else "timeout")
    return {"status": status, "z": z, "cost": cost, "stats": st}


def _res_hitting(inst, ws, z, time_limit=None):
    """Fewest deletions of edges present under z that hit every witness in ws."""
    if not ws:
        return set(), {"nodes": 0}
    m = Model()
    var = {}
    for w in ws:
        coefs = []
        for e in inst.witnesses[w]:
            if z[e] and 0 in inst.dom[e]:
                if e not in var:
                    var[e] = m.var(0, 1, 1.0)
                coefs.append((var[e], 1))
        if not coefs:
            return None, {"nodes": 0}
        m.row(coefs, lo=1)
    res = m.solve(time_limit=time_limit)
    if res["obj"] is None or res["obj"] == math.inf:
        return None, res
    return {e for e, j in var.items() if res["x"][j] > 0.5}, res


def _res(inst, time_limit):
    D, st = _res_hitting(inst, alive(inst, inst.z0), inst.z0, time_limit=time_limit)
    out = {"stats": {"nodes": st.get("nodes", 0)}}
    if D is None:
        out.update(status="infeasible" if st.get("obj") == math.inf or "obj" not in st else "timeout",
                   z=None, cost=None)
    else:
        out.update(status="optimal", z=LazyZ(inst.z0, {e: 0 for e in D}), cost=len(D))
    return out


def _with_witnesses(inst, wits):
    """A copy of inst with other target witnesses (shares the key indexes)."""
    from .instance import Instance
    I2 = Instance(inst.z0, inst.dom, wits, inst.keys, inst.objects, inst.assocs, inst.scopes,
                  edge_info=inst.edge_info, name=inst.name + ":repair")
    for a in ("edge_assocs", "edge_scopes", "obj_row", "tup_row", "_base", "eid", "rho"):
        if hasattr(inst, a):
            setattr(I2, a, getattr(inst, a))
    return I2


def _res_repair(inst, left, rounds=5):
    """RES, then a repair priced by GF's flows: the deletions D become
    single-edge witnesses, so GF finds the cheapest key-valid intervention
    that keeps every edge of D deleted. If the repair makes a witness
    present again, RES runs again on the repaired graph (at most `rounds`)."""
    import numpy as np
    from . import gf
    D = set()
    z = LazyZ(inst.z0, {})
    st = {"rounds": 0}
    for r in range(rounds):
        st["rounds"] = r + 1
        ws = alive(inst, z)
        if not ws:
            return {"status": "optimal", "z": z, "stats": st}
        new, _ = _res_hitting(inst, ws, z, time_limit=left())
        if new is None:
            return {"status": "failed", "z": None, "stats": dict(st, why="no deletion hits a witness")}
        D |= new
        wits = sorted((e,) for e in D)
        I2 = _with_witnesses(inst, wits)
        X = gf.prepare(inst)        # cached; only the witness arrays change
        w_p = np.arange(len(wits) + 1, dtype=np.int32)
        w_e = np.asarray([e for (e,) in wits], dtype=np.int32)
        I2._native = dict(X, w_p=w_p, w_e=w_e, W=len(wits))
        g = gf.run(I2, time_limit=left())
        if g["status"] == "infeasible":
            return {"status": "failed", "z": None, "stats": dict(st, why="no repair keeps the deletions")}
        if g["z"] is None:
            return {"status": "timeout", "z": None, "stats": st}
        z = g["z"]
    if alive(inst, z):
        return {"status": "failed", "z": None, "stats": dict(st, why="witnesses reappear")}
    return {"status": "optimal", "z": z, "stats": st}


def deletions_only(inst):
    """A copy of inst in which every absent edge stays absent."""
    I2 = copy.copy(inst)
    I2.dom = [d if inst.z0[e] else (0,) for e, d in enumerate(inst.dom)]
    return I2


def simple_cone(inst):
    """The simple cone: GF's cone computed with every absent edge fixed
    absent, i.e., through the witnesses and key matches present now; only
    its present edges become variables."""
    return sorted(e for e in target_cone(deletions_only(inst))[0] if inst.z0[e])


def run(method, inst, time_limit=3600.0):
    if method not in METHODS:
        raise ValueError(f"unknown method {method}")
    cone = None
    if method.startswith("GF") or method == "RES-Repair":
        from . import gf
        gf.prepare(inst)            # export to the native arrays: loading, not timed
        gf.lib()
    if method == "HiGHS-simple-cone":
        cone = simple_cone(inst)
    if method == "HiGHS-deletions-only":
        inst = deletions_only(inst)
        cone = sorted(target_cone(inst)[0])
    # solver libraries are loaded before timing (a cold import of highspy
    # takes about 0.1 s); a CP-SAT process has loaded OR-Tools, whose bundled
    # HiGHS clashes with highspy
    if method != "CP-SAT":
        import highspy  # noqa: F401
    t0 = time.perf_counter()
    deadline = t0 + time_limit
    left = lambda: max(deadline - time.perf_counter(), 0.01)
    if method.startswith("GF"):
        out = _gf(inst, method, time_limit, t0)
        if out["status"] == "error":
            raise RuntimeError("native core error")
    elif method in ("HiGHS", "SCIP", "CP-SAT", "HiGHS-simple-cone", "HiGHS-deletions-only"):
        solver = {"SCIP": "scip", "CP-SAT": "cpsat"}.get(method, "highs")
        out = _ilp_result(*ilp.edge_ilp(inst, edges=cone, time_limit=time_limit, solver=solver,
                                        workers=8 if method == "CP-SAT" else 1))
        if cone is not None:
            out["stats"]["cone_edges"] = len(cone)
    elif method == "RES":
        out = _res(inst, time_limit)
    else:
        out = _res_repair(inst, left)
    out["time"] = time.perf_counter() - t0
    out["z"] = materialize(out["z"])        # outside the timed region
    if out["z"] is not None:
        ok, cost, why = validate.check(inst, out["z"])
        out.update(valid=ok, cost=cost, why=why[:3])
    else:
        out["valid"] = False
    return out
