"""GF (Algorithm 1): Python side of the native core (native/gfcore.cpp).

prepare(inst) exports a compiled instance to flat int32 arrays once (part
of loading, not timed). run(inst, ...) calls the core, which computes the
target cone, propagates, filters, forms and prices the groups, and builds
the selection program (Equation 4); the joint part of that program, if
any, is solved here with HiGHS, and the answer is decoded.
"""
import ctypes
import math
import os
import time

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_LIB = None


def lib():
    global _LIB
    if _LIB is None:
        path = os.environ.get("GF_LIB") or os.path.join(_HERE, "native", "libgfcore.so")
        _LIB = ctypes.CDLL(path)
        _LIB.gf_run.restype = ctypes.c_int
        _LIB.gf_out_size.restype = ctypes.c_longlong
        _LIB.gf_stat_key.restype = ctypes.c_char_p
        _LIB.gf_stat_val.restype = ctypes.c_longlong
        _LIB.gf_reserve.restype = None
        _LIB.gf_check.restype = ctypes.c_int
    return _LIB


def _i32(x):
    return np.ascontiguousarray(np.asarray(x, dtype=np.int32))


def _base_arrays(inst):
    """Arrays that depend only on keys and scopes (shared across targets)."""
    obj_id, tup_id = {}, {}
    oid = lambda o: obj_id.setdefault(o, len(obj_id))
    tid = lambda t: tup_id.setdefault(t, len(tup_id))
    A, C = len(inst.assocs), len(inst.scopes)
    a_key = np.empty(A, np.int32); a_obj = np.empty(A, np.int32); a_tup = np.empty(A, np.int32)
    orow = np.empty(A, np.int32); trow = np.empty(A, np.int32)
    row_id = {}
    row_lo, row_hi, row_key, row_isobj = [], [], [], []
    members = []

    def row(key, isobj, lo, hi):
        r = row_id.get(key)
        if r is None:
            r = row_id[key] = len(row_lo)
            row_lo.append(lo); row_hi.append(hi); row_key.append(key[1]); row_isobj.append(isobj)
            members.append([])
        return r
    for i, a in enumerate(inst.assocs):
        a_key[i] = a.key; a_obj[i] = oid(a.obj); a_tup[i] = tid(a.tup)
        lo, hi = inst.row_bounds(a.key, a.obj)
        orow[i] = row(("o", a.key, a.obj), 1, lo, hi)
        trow[i] = row(("t", a.key, a.tup), 0, 0, 1)
        members[orow[i]].append(i); members[trow[i]].append(i)
    row_p = np.zeros(len(members) + 1, np.int64)
    row_p[1:] = np.cumsum([len(m) for m in members])
    row_a = np.fromiter((x for m in members for x in m), np.int32, count=int(row_p[-1]))
    conds = [a.supports for a in inst.assocs] + [c.supports for c in inst.scopes]
    cond_sp = np.zeros(len(conds) + 1, np.int64)
    cond_sp[1:] = np.cumsum([len(s) for s in conds])
    sups = [s for ss in conds for s in ss]
    sup_ep = np.zeros(len(sups) + 1, np.int64)
    sup_ep[1:] = np.cumsum([len(s) for s in sups])
    sup_e = np.fromiter((e for s in sups for e in s), np.int32, count=int(sup_ep[-1]))
    s_key = _i32([c.key for c in inst.scopes]); s_obj = _i32([oid(c.obj) for c in inst.scopes])
    s_req = _i32([1 if c.required else 0 for c in inst.scopes])
    K = len(inst.keys)
    kM = _i32([1 if k.mandatory else 0 for k in inst.keys]); kS = _i32([1 if k.singleton else 0 for k in inst.keys])
    kos = [sorted(oid(o) for o in inst.objects[k]) for k in range(K)]
    ko_p = np.zeros(K + 1, np.int64); ko_p[1:] = np.cumsum([len(x) for x in kos])
    ko = np.fromiter((x for l in kos for x in l), np.int32, count=int(ko_p[-1]))
    # edge -> conditions
    n = inst.n_edges
    ec = [None] * n
    for e in range(n):
        lst = inst.edge_assocs[e]
        ls2 = inst.edge_scopes[e]
        if ls2:
            lst = list(lst) + [A + c for c in ls2]
        ec[e] = lst
    return dict(A=A, C=C, R=len(row_lo), K=K, a_key=a_key, a_obj=a_obj, a_tup=a_tup, orow=orow, trow=trow,
                cond_sp=_i32(cond_sp), sup_ep=_i32(sup_ep), sup_e=sup_e, row_lo=_i32(row_lo), row_hi=_i32(row_hi),
                row_p=_i32(row_p), row_a=row_a, row_key=_i32(row_key), row_isobj=_i32(row_isobj),
                kM=kM, kS=kS, ko_p=_i32(ko_p), ko=ko, s_key=s_key, s_obj=s_obj, s_req=s_req, ec=ec, n=n)


def prepare(inst):
    if getattr(inst, "_native", None) is not None:
        return inst._native
    base = getattr(inst, "_base", None)
    if base is not None:
        if getattr(base, "_native_base", None) is None:
            base._native_base = _base_arrays(base)
        B = base._native_base
    else:
        B = _base_arrays(inst)
    n = inst.n_edges
    ec = B["ec"]
    lens = np.fromiter((len(ec[e]) if e < B["n"] else 0 for e in range(n)), np.int64, count=n)
    e_cp = np.zeros(n + 1, np.int64); e_cp[1:] = np.cumsum(lens)
    e_c = np.fromiter((c for e in range(min(n, B["n"])) for c in ec[e]), np.int32, count=int(e_cp[-1]))
    W = inst.witnesses
    w_p = np.zeros(len(W) + 1, np.int64); w_p[1:] = np.cumsum([len(s) for s in W])
    w_e = np.fromiter((e for s in W for e in s), np.int32, count=int(w_p[-1]))
    z0 = np.ascontiguousarray(np.asarray(inst.z0, dtype=np.int8))
    dom = np.ascontiguousarray(np.asarray([(1 if 0 in d else 0) | (2 if 1 in d else 0) for d in inst.dom], dtype=np.int8))
    inst._native = dict(B, n=n, e_cp=_i32(e_cp), e_c=e_c, w_p=_i32(w_p), w_e=w_e, W=len(W), z0=z0, dom=dom)
    L = lib()
    L.gf_reserve(n, B["A"], B["C"], B["R"])     # the core's scratch arrays, mapped once per instance
    return inst._native


def _ptr(a, t=ctypes.c_int32):
    return a.ctypes.data_as(ctypes.POINTER(t))


def _arrays(X):
    """Pointers to the instance arrays, in the order of the core's
    signature (cached with the arrays)."""
    P = X.get("_ptrs")
    if P is None or P[0] is not X["w_e"]:
        P = (X["w_e"], [_ptr(X["z0"], ctypes.c_int8), _ptr(X["dom"], ctypes.c_int8)] +
             [_ptr(X[k]) for k in ("a_key", "a_obj", "a_tup", "orow", "trow", "cond_sp", "sup_ep", "sup_e",
                                   "e_cp", "e_c", "row_lo", "row_hi", "row_p", "row_a", "row_key", "row_isobj",
                                   "w_p", "w_e", "kM", "kS", "ko_p", "ko", "s_key", "s_obj", "s_req")])
        X["_ptrs"] = P
    return P[1]


def check(inst, z, L=None, wmask=None):
    """gf_check: is z (a LazyZ) a solution of the whole instance?"""
    X = prepare(inst)
    L = L or lib()
    ch = z.ch
    ce = np.fromiter(ch.keys(), np.int32, count=len(ch)); cv = np.fromiter(ch.values(), np.int32, count=len(ch))
    return L.gf_check(X["n"], X["A"], X["C"], X["R"], X["W"], X["K"], *_arrays(X), len(ch), _ptr(ce), _ptr(cv),
                      _ptr(wmask, ctypes.c_int8) if wmask is not None else None) == 1


def run(inst, time_limit=3600.0, lazy_price=False, budget0=256, growth=4, theta=16, **kw):
    """lazy_price: truncated cones (Section 4.4, "Large cones"). The cone grows
    breadth-first from the target's witnesses with an edge budget; rows the
    truncated cone does not reach completely are dropped, so every group at
    its border is priced by a lower bound (a relaxation of the cone
    problem), the groups inside it exactly. If the optimum of the
    relaxation is a solution of the whole instance, it is optimal. A
    relaxation without solution proves infeasibility. Otherwise the round
    also solves the restriction (the cone's outside frozen at z0), whose
    optimum is a solution: optimal if it meets the lower bound. Otherwise
    the budget grows (times growth). A cone with at most theta times the
    budget edges is taken whole (plain GF), which bounds the rounds spent
    on a target whose optimum is not local."""
    if not lazy_price:
        return _run(inst, time_limit=time_limit, **kw)
    t0 = time.perf_counter()
    X = prepare(inst)
    L = lib()
    wm = kw.get("wmask")
    left = lambda: max(time_limit - (time.perf_counter() - t0), 0.01)
    feasible = lambda z: check(inst, z, L, wm)
    budget, rounds, ub_hits = int(budget0), 0, 0
    while True:
        rounds += 1
        # lower bound: the cone's outside dropped (or the whole cone)
        r = _run(inst, time_limit=left(), cone_budget=budget, cone_theta=theta, **kw)
        st = r["stats"]
        if r["status"] != "optimal" or not st.get("cone_truncated") or feasible(r["z"]):
            break
        budget = st.get("cone_budget", budget)
        # upper bound: the cone's outside frozen; optimal once it meets the bound
        u = _run(inst, time_limit=left(), cone_budget=budget, cone_mode=1, **kw)
        if u["status"] == "wide":
            r = u
            break
        if u["status"] == "optimal" and u["cost"] == r["cost"] and feasible(u["z"]):
            r = u; ub_hits = 1
            break
        if time.perf_counter() - t0 > time_limit:
            r = {"status": "timeout", "z": None, "cost": None, "stats": st}
            break
        budget = growth * max(budget, st.get("cone_edges", 0))
    r["stats"] = dict(r["stats"], lazy_rounds=rounds, lazy_ub=ub_hits, t_core=time.perf_counter() - t0)
    return r


def _run(inst, time_limit=3600.0, cone=True, filtering=True, coarsening=True, incremental=True,
         decomposition=True, branch_limit=4, antichain_limit=64, enum_limit=256, merge_limit=0, lazy=True, master_bb=50000, witness_classes=True,
         wmask=None, stop_if_wide=0, stop_if_small=0, cone_budget=0, cone_mode=0, cone_theta=1,
         wide_bb=50000, wide_min=10000):
    """wmask: int8 array over the target's witnesses; only marked ones are
    enforced (witness generation), all of them still block alternatives.
    stop_if_wide > 0: return status "wide" if the groups left without a menu
    (after the search) have at least this many edges in total, on a whole
    cone (on a truncated one they are provisional: the cone grows).
    stop_if_small > 0: also return "wide" if any such group is left and the
    cone (of this round) has at most this many edges.
    cone_budget > 0: truncated cone (see run). wide_bb: budget (nodes plus
    prices) of the search over groups too wide for a menu, used for
    components whose wide groups have at least wide_min edges (0: off; such
    groups then always enter the joint program at edge level)."""
    t0 = time.perf_counter()
    X = prepare(inst)
    L = lib()
    status = L.gf_run(X["n"], X["A"], X["C"], X["R"], X["W"], X["K"], *_arrays(X),
                      int(cone), int(filtering), int(coarsening), int(incremental), int(branch_limit),
                      int(antichain_limit), ctypes.c_double(time_limit), int(decomposition), int(enum_limit),
                      int(merge_limit), int(lazy), ctypes.c_longlong(int(master_bb)), int(witness_classes),
                      _ptr(wmask, ctypes.c_int8) if wmask is not None else None, ctypes.c_longlong(int(cone_budget)), int(cone_mode), int(cone_theta),
                      ctypes.c_longlong(int(wide_bb)), ctypes.c_longlong(int(wide_min)))
    st = {L.gf_stat_key(i).decode(): L.gf_stat_val(i) for i in range(L.gf_nstats())}
    t_core = time.perf_counter() - t0
    st["t_core"] = t_core
    if status == 1:
        return {"status": "infeasible", "z": None, "cost": math.inf, "stats": st}
    if status == 2:
        return {"status": "timeout", "z": None, "cost": None, "stats": st}
    if status == 3:
        return {"status": "error", "z": None, "cost": None, "stats": st}
    out = np.empty(L.gf_out_size(), dtype=np.int64)
    L.gf_out(out.ctypes.data_as(ctypes.POINTER(ctypes.c_longlong)))
    out = out.tolist()
    p = 1
    nf = out[p]; p += 1
    fixed = out[p:p + 2 * nf]; p += 2 * nf
    nR = out[p]; p += 1
    R, wid = [], []
    for _ in range(nR):
        wid.append(out[p]); ln = out[p + 1]; R.append(tuple(out[p + 2:p + 2 + ln])); p += 2 + ln
    nm = out[p]; p += 1
    menus = []
    for _ in range(nm):
        np_ = out[p]; p += 1
        plans = []
        for _ in range(np_):
            cost = out[p]; nc = out[p + 1]; cov = frozenset(out[p + 2:p + 2 + nc]); p += 2 + nc
            nch = out[p]; p += 1
            ch = {out[p + 2 * i]: out[p + 2 * i + 1] for i in range(nch)}; p += 2 * nch
            plans.append((cost, cov, ch))
        menus.append(plans)
    nphys = out[p]; p += 1
    phys = []
    for _ in range(nphys):
        ln = out[p]; phys.append(out[p + 1:p + 1 + ln]); p += 1 + ln
    if phys:            # wide groups left for the joint program (after the search)
        st["phys_left"] = len(phys); st["phys_edges"] = sum(map(len, phys))
    if phys and ((stop_if_wide and st["phys_edges"] >= stop_if_wide and not st.get("cone_truncated"))
                 or (stop_if_small and st.get("cone_edges", 0) <= stop_if_small)):
        # large groups without a menu, or a small cone (a core cheap to rerun): the caller
        # switches to witness generation
        return {"status": "wide", "z": None, "cost": None, "stats": st}
    # plan selection: enumeration choices and the joint program, built natively
    nm2 = out[p]; p += 1
    choice_idx = out[p:p + nm2]; p += nm2
    ntab = out[p]; p += 1
    table = []
    for _ in range(ntab):
        nc = out[p]; p += 1
        combos = []
        for _ in range(nc):
            k = out[p]; p += 1
            combos.append([(out[p + 2 * i], out[p + 2 * i + 1]) for i in range(k)]); p += 2 * k
        table.append(combos)
    nv = out[p]; obj_const = out[p + 1]; p += 2
    V = np.array(out[p:p + 6 * nv], dtype=np.int64).reshape(-1, 6) if nv else np.zeros((0, 6), np.int64); p += 6 * nv
    nr = out[p]; p += 1
    RB = np.array(out[p:p + 2 * nr], dtype=np.float64).reshape(-1, 2) if nr else np.zeros((0, 2)); p += 2 * nr
    nnz = out[p]; p += 1
    starts = out[p:p + nr]; p += nr
    idx = out[p:p + nnz]; p += nnz
    val = out[p:p + nnz]; p += nnz
    choice = [menus[g][choice_idx[g]] for g in range(len(menus))]
    zphys = {}
    if nv:
        import highspy
        from .milp import INF as HINF
        h = highspy.Highs()
        h.setOptionValue("output_flag", False); h.setOptionValue("threads", 1)
        h.setOptionValue("mip_rel_gap", 0.0); h.setOptionValue("mip_abs_gap", 0.0); h.setOptionValue("random_seed", 0)
        h.setOptionValue("time_limit", float(max(time_limit - (time.perf_counter() - t0), 0.01)))
        lp = highspy.HighsLp()
        lp.num_col_ = nv; lp.num_row_ = nr
        lp.col_cost_ = V[:, 2].astype(float); lp.col_lower_ = V[:, 0].astype(float); lp.col_upper_ = V[:, 1].astype(float)
        lo = RB[:, 0].copy(); hi = RB[:, 1].copy()
        lo[lo < -1e17] = -HINF; hi[hi > 1e17] = HINF
        lp.row_lower_ = lo; lp.row_upper_ = hi
        lp.a_matrix_.format_ = highspy.MatrixFormat.kRowwise
        lp.a_matrix_.num_col_ = nv; lp.a_matrix_.num_row_ = nr
        lp.a_matrix_.start_ = np.array(list(starts) + [nnz], dtype=np.int32)
        lp.a_matrix_.index_ = np.array(idx, dtype=np.int32)
        lp.a_matrix_.value_ = np.array(val, dtype=float)
        lp.integrality_ = [highspy.HighsVarType.kInteger] * nv
        h.passModel(lp)
        h.run()
        stt = h.getModelStatus()
        st["select_ilps"] = 1
        st["select_nodes"] = int(getattr(h.getInfo(), "mip_node_count", 0) or 0)
        if stt == highspy.HighsModelStatus.kInfeasible:
            return {"status": "infeasible", "z": None, "cost": math.inf, "stats": st}
        if stt != highspy.HighsModelStatus.kOptimal:
            return {"status": "timeout", "z": None, "cost": None, "stats": st}
        x = h.getSolution().col_value
        for v in range(nv):
            t, a, b = V[v, 3], V[v, 4], V[v, 5]
            if t == 0:
                zphys[int(a)] = int(round(x[v]))
            elif t == 3 and x[v] > 0.5:
                for g_, pj in table[int(a)][int(b)]:
                    choice[g_] = menus[g_][pj]
    from .lazyz import LazyZ
    ch = {}
    for i in range(0, len(fixed), 2):
        ch[fixed[i]] = fixed[i + 1]
    for p_ in choice:
        ch.update(p_[2])
    ch.update(zphys)
    z0 = inst.z0
    ch = {e: v for e, v in ch.items() if v != z0[e]}
    st["t_select"] = time.perf_counter() - t0 - t_core
    return {"status": "optimal", "z": LazyZ(z0, ch), "cost": len(ch), "stats": st}
