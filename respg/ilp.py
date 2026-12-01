"""The complete integer program: one 0/1 variable per edge of the compiled
instance (its final status), with the witness, scope, and key rows.

edge_ilp(inst) solves it over the whole instance (the HiGHS, SCIP, and
CP-SAT baselines). `edges` restricts the variables to a subset, the other
edges keep their initial status (HiGHS on the simple cone or on a target
cone); `fix` maps edges to forced statuses.
"""
import math

from .lazyz import LazyZ
from .milp import Model, INF


def _reduce(sup, var_of, z0):
    """Split a support into variable edges; None if a constant edge is inactive."""
    out = []
    for e in sup:
        if e in var_of:
            out.append(e)
        elif not z0[e]:
            return None
    return tuple(out)


def build(inst, edges=None, fix=None):
    fix = fix or {}
    z0 = inst.z0
    if edges is None:
        edges = range(inst.n_edges)
    m = Model()
    var_of = {}
    obj_const = 0
    for e in edges:
        lo, hi = min(inst.dom[e]), max(inst.dom[e])
        if e in fix:
            lo = hi = fix[e]
        if z0[e]:
            obj_const += 1
            var_of[e] = m.var(lo, hi, -1.0)
        else:
            var_of[e] = m.var(lo, hi, 1.0)
    edge_set = var_of
    pi_of = {}

    def pi(sup):
        """Variable (or constant 0/1) for the conjunction of a reduced support."""
        if sup is None:
            return 0
        if len(sup) == 0:
            return 1
        if len(sup) == 1:
            return ("v", var_of[sup[0]])
        key = tuple(sorted(sup))
        if key not in pi_of:
            p = m.var(0, 1, 0.0)
            for e in key:
                m.row([(p, 1), (var_of[e], -1)], hi=0)
            m.row([(p, 1)] + [(var_of[e], -1) for e in key], lo=1 - len(key))
            pi_of[key] = ("v", p)
        return pi_of[key]

    u_of = {}

    def u(i):
        if i in u_of:
            return u_of[i]
        a = inst.assocs[i]
        terms = [pi(_reduce(s, edge_set, z0)) for s in a.supports]
        if any(t == 1 for t in terms):
            u_of[i] = 1
        else:
            vs = [t for t in terms if t != 0]
            if not vs:
                u_of[i] = 0
            elif len(vs) == 1:
                u_of[i] = vs[0]          # u_a equals its only support
            else:
                x = m.var(0, 1, 0.0)
                for t in vs:
                    m.row([(x, 1), (t[1], -1)], lo=0)
                m.row([(x, 1)] + [(t[1], -1) for t in vs], hi=0)
                u_of[i] = ("v", x)
        return u_of[i]

    def card_row(ids, lo, hi):
        const, coefs = 0, []
        for i in ids:
            t = u(i)
            if t == 1:
                const += 1
            elif t != 0:
                coefs.append((t[1], 1))
        lo2 = lo - const if lo is not None else -INF
        hi2 = hi - const if hi is not None else INF
        if not coefs:
            if (lo is not None and const < lo) or (hi is not None and const > hi):
                return False
            return True
        m.row(coefs, lo=lo2, hi=hi2)
        return True

    ok = True
    # key rows of the associations touching the variable edges
    touched = set()
    for e in edge_set:
        touched.update(inst.edge_assocs[e])
    rows_o, rows_t = set(), set()
    for i in touched:
        a = inst.assocs[i]
        rows_o.add((a.key, a.obj)); rows_t.add((a.key, a.tup))
    rows = [(inst.obj_row[(k, o)],) + tuple(inst.row_bounds(k, o)) for (k, o) in rows_o]
    rows += [(inst.tup_row[(k, v)], None, 1) for (k, v) in rows_t]
    for ids, lo, hi in rows:
        ok &= card_row(ids, lo, hi)
    # scope conditions touching the variable edges
    scopes = set()
    for e in edge_set:
        scopes.update(inst.edge_scopes[e])
    for i in scopes:
        c = inst.scopes[i]
        if c.required:
            terms = [pi(_reduce(s, edge_set, z0)) for s in c.supports]
            if any(t == 1 for t in terms):
                continue
            vs = [(t[1], 1) for t in terms if t != 0]
            if not vs:
                ok = False
            else:
                m.row(vs, lo=1)
        else:
            for s in c.supports:
                r = _reduce(s, edge_set, z0)
                if r is None:
                    continue
                if len(r) == 0:
                    ok = False
                    continue
                m.row([(var_of[e], -1) for e in r], lo=1 - len(r))
    # every witness loses an edge
    for sup in inst.witnesses:
        r = _reduce(sup, edge_set, z0)
        if r is None:
            continue
        if len(r) == 0:
            ok = False
            continue
        m.row([(var_of[e], -1) for e in r], lo=1 - len(r))
    return m, var_of, obj_const, ok


def edge_ilp(inst, edges=None, fix=None, time_limit=None, solver="highs", workers=1):
    """Solve with solver "highs", "scip", or "cpsat" (`workers` threads);
    return (status vector or None, cost (inf if infeasible, None on
    timeout), stats)."""
    m, var_of, const, ok = build(inst, edges, fix)
    stats = {"vars": m.n_vars, "rows": len(m.rlo), "nnz": len(m.idx)}
    if not ok:
        return None, math.inf, dict(stats, status="Infeasible", nodes=0, time=0.0)
    if m.n_vars == 0:           # nothing to decide: the current graph is the answer
        return LazyZ(inst.z0, {}), round(const), dict(stats, status="Optimal", nodes=0, time=0.0)
    if solver == "cpsat":
        res = m.solve_cpsat(time_limit=time_limit, workers=workers)
    elif solver == "scip":
        res = m.solve_scip(time_limit=time_limit)
    else:
        res = m.solve(time_limit=time_limit)
    stats.update({k: res[k] for k in ("status", "nodes", "time")})
    if res["obj"] is None:
        return None, None, stats
    if res["obj"] == math.inf:
        return None, math.inf, stats
    x = res["x"]; z0 = inst.z0
    ch = {}
    for e, j in var_of.items():
        v = int(round(x[j]))
        if v != z0[e]:
            ch[e] = v
    return LazyZ(z0, ch), round(res["obj"] + const), stats
