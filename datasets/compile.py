"""Compile a workload from its Neo4j copy (Section 4.1, Lemma C.1).

  base_<ws>.pkl     the keys compiled on G+ (the graph with every alternative
                    edge present): editable edges, key associations
                    (object, descriptor, supports), scope conditions
  targets_<ws>.pkl  up to N bindings per target template, each with the
                    supports of its witnesses on G+ (10 to 10^4 witnesses,
                    at least one in G; fewer than 10 if too few bindings)

A support is a tuple of Neo4j relationship ids; the loader (respg/loader.py)
maps them to edge numbers.

Usage: python -m datasets.compile OUT WORKLOAD [N]     (N = 20)
"""
import json
import pickle
import random
import re
import sys
import time
from collections import defaultdict

from .db import driver, run
from .workloads import WORKLOADS, rho_pattern

SEED = 20261019


def compile_base(ws):
    w = WORKLOADS[ws]
    d = driver(ws)
    R = w["RHO"]
    types = f"{R}|CAND_{R}"
    eid, etype = {}, []

    def E(x, t):
        if x not in eid:
            eid[x] = len(etype)
            etype.append(t)
        return eid[x]
    keys, objects, assocs, scopes = [], [], [], []
    t0 = time.time()
    only = set(w["KEYS"])
    # K1: (prop, container); a key not in KEYS keeps its index but constrains no object
    lab = w.get("K1_LABEL")
    keys.append(("K1", w.get("K1_MODE", "ID")))
    if "K1" in only:
        objects.append(sorted({x["a"] for x in run(d, f"MATCH (a:{lab}) RETURN elementId(a) AS a")}))
        for x in run(d, f"MATCH (a:{lab}) MATCH {rho_pattern(w, 'a', 'c', 'r', types)} "
                        f"RETURN elementId(a) AS a, {w['PROP']} AS p, elementId(c) AS c, elementId(r) AS r, type(r) AS t"):
            assocs.append((0, x["a"], (json.dumps(x["p"], default=str), x["c"]), [(E(x["r"], x["t"]),)]))
    else:
        objects.append([])
    # K2: the container, over a sub-label
    lab = w.get("K2_LABEL")
    keys.append(("K2", "E"))
    if "K2" in only:
        rows = run(d, f"MATCH (a:{lab}) MATCH {rho_pattern(w, 'a', 'c', 'r', types)} "
                      f"RETURN elementId(a) AS a, elementId(c) AS c, elementId(r) AS r, type(r) AS t")
        objects.append(sorted({x["a"] for x in run(d, f"MATCH (a:{lab}) RETURN elementId(a) AS a")}))
        for x in rows:
            assocs.append((1, x["a"], x["c"], [(E(x["r"], x["t"]),)]))
    else:
        objects.append([])
    # K3: anchored scope (an object with a current RHO edge), local descriptor
    rows = run(d, f"MATCH {rho_pattern(w, 'a', 'c', 'r', types)} WHERE a:{w['OBJ']} "
                  f"RETURN elementId(a) AS a, a.{w['UNIQUE']} AS u, elementId(r) AS r, type(r) AS t")
    by, uq = defaultdict(list), {}
    for x in rows:
        by[x["a"]].append((E(x["r"], x["t"]), x["t"]))
        uq[x["a"]] = x["u"]
    keys.append(("K3", "EM"))
    objects.append(sorted(a for a, rs in by.items() if any(t == R for _, t in rs)))
    for a, rs in by.items():
        req = any(t == R for _, t in rs)
        scopes.append((2, a, [(e,) for e, _ in rs], req))
        if req:
            assocs.append((2, a, ("u", json.dumps(uq[a], default=str)), [()]))
    d.close()
    edges = [None] * len(eid)
    for x, i in eid.items():
        edges[i] = x
    return dict(dataset=ws, edges=edges, etype=etype, keys=keys, objects=objects, assocs=assocs,
                scopes=scopes, rho=R, seconds=time.time() - t0)


def sample_targets(ws, n_bind=20, lo=10, hi=10000, max_tries=600):
    w = WORKLOADS[ws]
    d = driver(ws)
    R = w["RHO"]
    out = []
    for tname, tq in w["targets"].items():
        q = tq.format(R=f"{R}|CAND_{R}")
        # return the ids and types of the matched relationships
        q = re.sub(r"RETURN \[([^\]]*)\] AS sup",
                   lambda m: "RETURN [" + ", ".join(f"elementId({v.strip()})" for v in m.group(1).split(",")) +
                             "] AS sup, [" + ", ".join(f"type({v.strip()})" for v in m.group(1).split(",")) + "] AS ty",
                   q)
        q += f" LIMIT {hi + 1}"
        uniq = {}
        for r in run(d, w["bind"][tname]):
            if r["b"] is not None:
                uniq.setdefault(repr(r["b"]), r["b"])
        binds = [uniq[k] for k in sorted(uniq)]
        random.Random(f"{SEED}-{ws}-{tname}").shuffle(binds)
        acc, fallback = [], []
        for b in binds[:max_tries]:
            rows = run(d, q, b=b)
            if not rows or len(rows) > hi:
                continue
            n_orig = sum(1 for r in rows if all(not t.startswith("CAND_") for t in r["ty"]))
            if n_orig == 0:
                continue
            item = dict(template=tname, binding=b, n_total=len(rows), n_orig=n_orig,
                        sups=[(tuple(r["sup"]), tuple(r["ty"])) for r in rows])
            (acc if len(rows) >= lo else fallback).append(item)
            if len(acc) >= n_bind:
                break
        acc += fallback[:max(0, n_bind - len(acc))]
        out += acc
        print(ws, tname, "bindings", len(acc), "witnesses", sorted(x["n_total"] for x in acc), flush=True)
    d.close()
    return out


if __name__ == "__main__":
    out, ws = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 20
    if ws != "ilpg_art_y":                  # T4-T5 of ILPG share the base of ilpg_art
        base = compile_base(ws)
        print(ws, "edges", len(base["edges"]), "assocs", len(base["assocs"]), "scopes", len(base["scopes"]),
              "objects", [len(o) for o in base["objects"]], f"{base['seconds']:.1f}s", flush=True)
        with open(f"{out}/base_{ws}.pkl", "wb") as f:
            pickle.dump(base, f, protocol=5)
    with open(f"{out}/targets_{ws}.pkl", "wb") as f:
        pickle.dump(sample_targets(ws, n), f, protocol=5)
