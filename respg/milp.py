"""Row-wise integer program, solved by HiGHS, CP-SAT, or SCIP (zero gap,
fixed seeds; HiGHS and SCIP with one thread)."""
import math
import time
import numpy as np

INF = math.inf          # equals highspy.kHighsInf; highspy is imported lazily so that
                        # OR-Tools (which bundles its own HiGHS) can load in CP-SAT runs


class Model:
    def __init__(self):
        self.lb, self.ub, self.cost, self.integer = [], [], [], []
        self.rlo, self.rhi, self.starts, self.idx, self.val = [], [], [], [], []

    def var(self, lb=0.0, ub=1.0, cost=0.0, integer=True):
        self.lb.append(lb); self.ub.append(ub); self.cost.append(cost); self.integer.append(integer)
        return len(self.lb) - 1

    def row(self, coefs, lo=-INF, hi=INF):
        """coefs: list of (var, coef)."""
        merged = {}
        for v, c in coefs:
            merged[v] = merged.get(v, 0.0) + c
        self.starts.append(len(self.idx))
        for v, c in merged.items():
            if c != 0:
                self.idx.append(v); self.val.append(c)
        self.rlo.append(lo); self.rhi.append(hi)

    @property
    def n_vars(self):
        return len(self.lb)

    def solve(self, time_limit=None, threads=1):
        import highspy
        h = highspy.Highs()
        h.setOptionValue("output_flag", False)
        h.setOptionValue("threads", threads)
        h.setOptionValue("mip_rel_gap", 0.0)
        h.setOptionValue("mip_abs_gap", 0.0)
        h.setOptionValue("random_seed", 0)
        if time_limit is not None:
            h.setOptionValue("time_limit", float(max(time_limit, 0.01)))
        lp = highspy.HighsLp()
        n, m = len(self.lb), len(self.rlo)
        lp.num_col_ = n
        lp.num_row_ = m
        lp.col_cost_ = np.array(self.cost, dtype=float)
        lp.col_lower_ = np.array(self.lb, dtype=float)
        lp.col_upper_ = np.array(self.ub, dtype=float)
        lp.row_lower_ = np.array(self.rlo, dtype=float)
        lp.row_upper_ = np.array(self.rhi, dtype=float)
        lp.a_matrix_.format_ = highspy.MatrixFormat.kRowwise
        lp.a_matrix_.num_col_ = n
        lp.a_matrix_.num_row_ = m
        lp.a_matrix_.start_ = np.array(self.starts + [len(self.idx)], dtype=np.int32)
        lp.a_matrix_.index_ = np.array(self.idx, dtype=np.int32)
        lp.a_matrix_.value_ = np.array(self.val, dtype=float)
        if any(self.integer):
            lp.integrality_ = [highspy.HighsVarType.kInteger if i else highspy.HighsVarType.kContinuous
                               for i in self.integer]
        t0 = time.perf_counter()
        h.passModel(lp)
        h.run()
        dt = time.perf_counter() - t0
        st = h.getModelStatus()
        info = h.getInfo()
        res = {"time": dt, "status": h.modelStatusToString(st), "nodes": int(getattr(info, "mip_node_count", 0) or 0),
               "nnz": len(self.idx), "vars": n, "rows": m}
        if st == highspy.HighsModelStatus.kOptimal:
            res["obj"] = info.objective_function_value
            res["x"] = list(h.getSolution().col_value)
        elif st == highspy.HighsModelStatus.kInfeasible:
            res["obj"] = math.inf
        else:
            res["obj"] = None   # time limit or other
            sol = h.getSolution()
            if getattr(sol, "value_valid", False):
                res["x"] = list(sol.col_value)
        return res

    def solve_cpsat(self, time_limit=None, workers=1):
        """Same model solved by OR-Tools CP-SAT (all variables are integral
        with integer coefficients in the edge-level program)."""
        from ortools.sat.python import cp_model
        m = cp_model.CpModel()
        xs = [m.NewIntVar(int(round(lb)), int(round(ub)), "") for lb, ub in zip(self.lb, self.ub)]
        starts = self.starts + [len(self.idx)]
        for r in range(len(self.rlo)):
            a, b = starts[r], starts[r + 1]
            expr = sum(int(round(self.val[k])) * xs[self.idx[k]] for k in range(a, b))
            lo, hi = self.rlo[r], self.rhi[r]
            if lo > -INF and hi < INF and lo == hi:
                m.Add(expr == int(round(lo)))
            else:
                if lo > -INF:
                    m.Add(expr >= int(math.ceil(lo - 1e-9)))
                if hi < INF:
                    m.Add(expr <= int(math.floor(hi + 1e-9)))
        m.Minimize(sum(int(round(c)) * x for c, x in zip(self.cost, xs) if c))
        s = cp_model.CpSolver()
        s.parameters.num_workers = workers
        s.parameters.random_seed = 0
        if time_limit is not None:
            s.parameters.max_time_in_seconds = float(max(time_limit, 0.01))
        t0 = time.perf_counter()
        st = s.Solve(m)
        dt = time.perf_counter() - t0
        res = {"time": dt, "status": s.StatusName(st), "nodes": int(s.NumBranches()),
               "nnz": len(self.idx), "vars": len(self.lb), "rows": len(self.rlo)}
        if st == cp_model.OPTIMAL:
            res["obj"] = s.ObjectiveValue()
            res["x"] = [s.Value(x) for x in xs]
        elif st == cp_model.INFEASIBLE:
            res["obj"] = math.inf
        else:
            res["obj"] = None
        return res

    def solve_scip(self, time_limit=None, threads=1):
        """Same model solved by SCIP (pyscipopt), one thread, zero gap.
        Building the pyscipopt model is row by row in Python, so "time" is
        the solve alone (optimize), as for the other solvers' stats."""
        from pyscipopt import Model as SModel, quicksum
        m = SModel()
        m.hideOutput()
        m.setParam("limits/gap", 0.0)
        m.setParam("limits/absgap", 0.0)
        m.setParam("parallel/maxnthreads", threads)
        m.setParam("randomization/randomseedshift", 0)
        if time_limit is not None:
            m.setParam("limits/time", float(max(time_limit, 0.01)))
        xs = [m.addVar(lb=lb if lb > -INF else None, ub=ub if ub < INF else None,
                       obj=c, vtype="I" if i else "C")
              for lb, ub, c, i in zip(self.lb, self.ub, self.cost, self.integer)]
        starts = self.starts + [len(self.idx)]
        for r in range(len(self.rlo)):
            a, b = starts[r], starts[r + 1]
            expr = quicksum(self.val[k] * xs[self.idx[k]] for k in range(a, b))
            lo, hi = self.rlo[r], self.rhi[r]
            if lo > -INF and hi < INF:
                m.addCons(lo <= (expr <= hi)) if lo != hi else m.addCons(expr == lo)
            elif lo > -INF:
                m.addCons(expr >= lo)
            elif hi < INF:
                m.addCons(expr <= hi)
        m.setMinimize()
        t0 = time.perf_counter()
        m.optimize()
        dt = time.perf_counter() - t0
        st = m.getStatus()
        res = {"time": dt, "status": st, "nodes": int(m.getNNodes()),
               "nnz": len(self.idx), "vars": len(self.lb), "rows": len(self.rlo)}
        if st == "optimal":
            res["obj"] = m.getObjVal()
            res["x"] = [m.getVal(x) for x in xs]
        elif st == "infeasible":
            res["obj"] = INF
        else:
            res["obj"] = None
        return res

