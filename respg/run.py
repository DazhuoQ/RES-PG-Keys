"""Run one method on one target of a compiled dataset, in a fresh process.

    python -m respg.run DATA DATASET TARGET METHOD OUT.jsonl [--limit SECONDS]

Loads base_<DATASET>.pkl and targets_<DATASET>.pkl from DATA, runs METHOD
(respg/methods.py) on target number TARGET with the time limit, and appends
one JSON line to OUT. The run happens in a forked child, which is killed
300 s after the limit (status "killed"). Loading is not timed.
"""
import argparse
import json
import multiprocessing as mp
import time
import traceback


def worker(data, ds, ti, method, limit, q):
    try:
        if method == "CP-SAT":
            # OR-Tools bundles its own HiGHS: load it before highspy (symbol clash)
            from ortools.sat.python import cp_model  # noqa: F401
        from . import loader, methods
        base = loader.load_base(ds, data)
        tg = loader.load_targets(ds, data)[ti]
        inst = loader.with_target(base, tg)
        r = methods.run(method, inst, limit)
        st = {k: (v if isinstance(v, (int, float, str)) else str(v)) for k, v in r.get("stats", {}).items()}
        if r.get("z") is not None:          # edits per variable type (e.g. CONTAINER_EXISTS: vertex deletions)
            by = {}
            for e in range(inst.n_edges):
                if r["z"][e] != inst.z0[e]:
                    t = inst.edge_info[e] if e < len(inst.edge_info) else "?"
                    by[t] = by.get(t, 0) + 1
            st["edits_by_type"] = json.dumps(by, sort_keys=True)
        q.put(dict(dataset=ds, target=ti, template=tg["template"], binding=str(tg["binding"]),
                   witnesses=tg["n_total"], orig_witnesses=tg["n_orig"], method=method,
                   status=r["status"], valid=r["valid"], cost=r["cost"] if r["z"] is not None else None,
                   time=r["time"], why=r.get("why"), stats=st,
                   inst=dict(edges=inst.n_edges, assocs=len(inst.assocs), scopes=len(inst.scopes))))
    except Exception:
        q.put(dict(dataset=ds, target=ti, method=method, status="error", error=traceback.format_exc()[-2000:]))


def run_job(data, ds, ti, method, limit, out):
    ctx = mp.get_context("fork")
    q = ctx.Queue()
    p = ctx.Process(target=worker, args=(data, ds, ti, method, limit, q))
    t0 = time.time()
    p.start()
    res = None
    while time.time() - t0 < limit + 300:
        try:
            res = q.get(timeout=1.0)
            break
        except Exception:
            if not p.is_alive() and q.empty():
                break
    if p.is_alive():
        p.kill()
    p.join()
    if res is None:
        res = dict(dataset=ds, target=ti, method=method, status="killed", time=time.time() - t0)
    with open(out, "a") as f:
        f.write(json.dumps(res, default=str) + "\n")
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data")
    ap.add_argument("dataset")
    ap.add_argument("target", type=int)
    ap.add_argument("method")
    ap.add_argument("out")
    ap.add_argument("--limit", type=float, default=1800.0)
    a = ap.parse_args()
    r = run_job(a.data, a.dataset, a.target, a.method, a.limit, a.out)
    print(json.dumps({k: r.get(k) for k in ("dataset", "target", "method", "status", "valid", "cost", "time")}))


if __name__ == "__main__":
    main()
