"""Settings of Section 5, derived from the compiled workloads.

A setting is a new dataset: a base dict b (as written by datasets/compile.py:
edges, etype, keys, objects, assocs, scopes, rho, ...) and its targets tg.
The functions below are pure except vertex_deletion and officer_deletion,
which read edge endpoints from Neo4j. All random choices are seeded.

  alternatives_kept     at most k alternatives per object (global)
  local_alternatives    the same, only for the objects near one target
  vertex_deletion       containers may be deleted (Q1)
  officer_deletion      ICIJ officers may be deleted (Q1, Q2, Q5)
  officer_cap           only officers with at most D directorships may be
                        deleted, globally or near one target (Q2)
  extended_icij         ICIJ case-study policy (Q5)
  coverage              the keys apply to a share of the objects (Q1)
  nested_subset         a share of the graph around one target (Q3)
  structure             editable edges of the graph, target, and cone
"""
import collections
import hashlib
import random

from respg import loader
from respg.cone import target_cone


def save(data, name, b, tg):
    import os
    import pickle
    for kind, obj in (("base", dict(b, dataset=name)), ("targets", tg)):
        tmp = f"{data}/{kind}_{name}.tmp"
        with open(tmp, "wb") as f:
            pickle.dump(obj, f, protocol=5)
        os.replace(tmp, f"{data}/{kind}_{name}.pkl")


def load(data, name):
    import pickle
    return (pickle.load(open(f"{data}/base_{name}.pkl", "rb")),
            pickle.load(open(f"{data}/targets_{name}.pkl", "rb")))


# ---------------------------------------------------------------- alternatives
def _alternatives_by_object(b, ds):
    """Alternatives per object in a seeded order (the object of an alternative
    edge is the first object whose key match or scope condition uses it)."""
    rho, T = b["rho"], b["etype"]
    obj_of = {}
    for o, sups in [(a[1], a[3]) for a in b["assocs"]] + [(s[1], s[2]) for s in b["scopes"]]:
        for x in sups:
            for v in x:
                if T[v] in (rho, "CAND_" + rho):
                    obj_of.setdefault(v, o)
    per = collections.defaultdict(list)
    for v, t in enumerate(T):
        if t == "CAND_" + rho:
            per[obj_of.get(v)].append(v)
    rnd = random.Random(f"altknob-{ds}")
    order = {o: rnd.sample(vs, len(vs)) for o, vs in sorted(per.items(), key=lambda kv: str(kv[0]))}
    return obj_of, order


def _drop_edges(b, targets, drop):
    """Remove variables (alternative edges) from a base and its targets."""
    T = b["etype"]
    dn = {b["edges"][v] for v in drop}
    keep = [i for i in range(len(T)) if i not in drop]
    new = {v: i for i, v in enumerate(keep)}
    m = lambda sups: [tuple(new[v] for v in x) for x in sups if not any(v in drop for v in x)]
    assocs = [(a[0], a[1], a[2], m(a[3])) for a in b["assocs"]]
    scopes = [(s[0], s[1], m(s[2]), s[3]) for s in b["scopes"]]
    nb = dict(b, edges=[b["edges"][v] for v in keep], etype=[T[v] for v in keep],
              assocs=[a for a in assocs if a[3]], scopes=[s for s in scopes if s[2]])
    ntg = []
    for t in targets:
        sups = [(n, ty) for n, ty in t["sups"] if not any(x in dn for x in n)]
        ntg.append(dict(t, sups=sups, n_total=len(sups),
                        n_orig=sum(1 for n, ty in sups if not any(y.startswith("CAND_") for y in ty))))
    return nb, ntg


def alternatives_kept(b, tg, ds, k):
    """Every object keeps at most k of its alternatives (seeded choice)."""
    _, order = _alternatives_by_object(b, ds)
    return _drop_edges(b, tg, {v for vs in order.values() for v in vs[k:]})


def local_alternatives(b, t, ds, ti, spec):
    """Only the objects in the full cone of target t (cone with every
    alternative) keep at most k alternatives; the others keep all of them, so
    the instance the solvers see barely changes while the target's cone
    shrinks. spec: "k", "all", or "kfP" (at most k, except the first P% of
    the local objects in a seeded order, which keep all). The same seeded
    order as alternatives_kept, so level k keeps a superset of its
    alternatives. Returns the base and the single target."""
    obj_of, order = _alternatives_by_object(b, ds)
    E = target_cone(loader.with_target(loader.from_dict(b, ds), t))[0]
    n_var = len(b["etype"])
    local = {obj_of[v] for v in E if v < n_var and v in obj_of}
    lo = sorted(local, key=str)
    random.Random(f"localfrac-{ds}-{ti}").shuffle(lo)
    kk, _, P = spec.partition("f")
    free = set() if not P else set(lo[:round(len(lo) * int(P) / 100)])
    drop = set() if spec == "all" else {v for o in local if o in order and o not in free for v in order[o][int(kk):]}
    nb, ntg = _drop_edges(b, [t], drop)
    return nb, ntg


# ------------------------------------------------------------- vertex deletion
CONTAINERS = {"wwc_squad": ("wwc2019", "Squad"), "fincen_ben": ("fincen", "Entity"),
              "so_acc": ("stackoverflow", "Question"), "ilpg_sw6": ("ilpg", "Law")}
_ENDS = ("UNWIND $ids AS i MATCH (x)-[r]->(y) WHERE elementId(r) = i "
         "RETURN i, elementId(x) AS x, elementId(y) AS y, labels(x) AS lx, labels(y) AS ly")


def _ends(d, ids):
    from datasets.db import run
    out, ids = {}, sorted(ids)
    for k in range(0, len(ids), 20000):
        for row in run(d, _ENDS, ids=ids[k:k + 20000]):
            out[row["i"]] = row
    return out


def vertex_deletion(b, tg, ds):
    """Containers may be deleted (Section 3.1): one Existence variable per
    container (type CONTAINER_EXISTS, deletable at cost 1). Every key match
    and scope condition through an editable edge into the container also
    needs it, and every witness needs the containers at the ends of its edges."""
    from datasets.db import driver
    db, cont = CONTAINERS[ds.split("@")[0]]
    rho = b["rho"]
    d = driver(db)
    ed = [i for i, t in enumerate(b["etype"]) if t in (rho, "CAND_" + rho)]
    E = _ends(d, [b["edges"][i] for i in ed])
    if any(b["edges"][i] not in E for i in ed):
        raise SystemExit(f"{ds}: editable edges missing in Neo4j")
    edges, etype, xid = list(b["edges"]), list(b["etype"]), {}

    def x(c):
        if c not in xid:
            xid[c] = len(edges)
            edges.append("vx|" + c)
            etype.append("CONTAINER_EXISTS")
        return xid[c]
    ce = {}
    for i in ed:
        r = E[b["edges"][i]]
        c = r["y"] if cont in r["ly"] else (r["x"] if cont in r["lx"] else None)
        if c is None:
            raise SystemExit(f"{ds}: edge {b['edges'][i]} has no {cont} end")
        ce[i] = x(c)
    add = lambda s: tuple(s) + tuple(sorted({ce[e] for e in s if e in ce}))
    nb = dict(b, edges=edges, etype=etype, del_types=["CONTAINER_EXISTS"],
              scopes=[(k, o, [add(s) for s in sups], req) for k, o, sups, req in b["scopes"]],
              assocs=[(k, o, t, [add(s) for s in sups]) for k, o, t, sups in b["assocs"]])
    W = _ends(d, {n for t in tg for names, _ in t["sups"] for n in names})
    d.close()
    ntg = []
    for t in tg:
        sups = []
        for names, types in t["sups"]:
            cs = sorted({v for n in names if n in W for v in (W[n]["x"], W[n]["y"]) if v in xid})
            sups.append((tuple(names) + tuple("vx|" + c for c in cs), tuple(types) + ("CONTAINER_EXISTS",) * len(cs)))
        ntg.append(dict(t, sups=sups))
    return nb, ntg


def icij_facts():
    """Directorships (officer, company, type), officers' country codes,
    companies' jurisdictions, and officers' addresses, from the ICIJ copy."""
    from datasets.db import driver, run
    d = driver("icij")
    q = lambda s: run(d, s)
    facts = dict(
        dir={r["r"]: (r["c"], r["a"], r["t"]) for r in q(
            "MATCH (c:Officer)-[r:DIRECTOR|CAND_DIRECTOR]->(a:Entity) "
            "RETURN elementId(r) AS r, elementId(c) AS c, elementId(a) AS a, type(r) AS t")},
        cc={r["c"]: r["v"] for r in q(
            "MATCH (c:Officer)-[:DIRECTOR|CAND_DIRECTOR]->(:Entity) RETURN DISTINCT elementId(c) AS c, c.country_codes AS v")},
        jur={r["a"]: r["v"] for r in q(
            "MATCH (:Officer)-[:DIRECTOR|CAND_DIRECTOR]->(a:Entity) RETURN DISTINCT elementId(a) AS a, a.jurisdiction AS v")},
        addr={})
    for r in q("MATCH (c:Officer)-[:registered_address]->(ad:Address) WHERE (c)-[:DIRECTOR|CAND_DIRECTOR]->(:Entity) "
               "RETURN elementId(c) AS c, collect(elementId(ad)) AS ads"):
        facts["addr"][r["c"]] = set(r["ads"])
    d.close()
    return facts


def officer_deletion(b, tg, facts):
    """ICIJ: officers may be deleted. One Existence variable per officer with
    a current or former directorship (type OFFICER_EXISTS); every K3 scope
    condition and key match through a directorship needs its officer, and
    every witness needs the officers of its directorships."""
    off = {r: c for r, (c, a, t) in facts["dir"].items()}
    rho = b["rho"]
    edges, etype, xid = list(b["edges"]), list(b["etype"]), {}

    def x(c):
        if c not in xid:
            xid[c] = len(edges)
            edges.append("off|" + c)
            etype.append("OFFICER_EXISTS")
        return xid[c]
    oe = {}
    for i, (e, t) in enumerate(zip(b["edges"], b["etype"])):
        if t in (rho, "CAND_" + rho):
            oe[i] = x(off[e])
    add = lambda s: tuple(s) + tuple(sorted({oe[e] for e in s if e in oe}))
    nb = dict(b, edges=edges, etype=etype, del_types=["OFFICER_EXISTS"],
              scopes=[(k, o, [add(s) for s in sups], req) for k, o, sups, req in b["scopes"]],
              assocs=[(k, o, t, [add(s) for s in sups]) for k, o, t, sups in b["assocs"]])
    ntg = []
    for t in tg:
        sups = []
        for names, types in t["sups"]:
            cs = sorted({off[n] for n, ty in zip(names, types) if ty in (rho, "CAND_" + rho)})
            sups.append((tuple(names) + tuple("off|" + c for c in cs), tuple(types) + ("OFFICER_EXISTS",) * len(cs)))
        ntg.append(dict(t, sups=sups))
    return nb, ntg


def _officer_degrees(b):
    off = {i for i, t in enumerate(b["etype"]) if t == "OFFICER_EXISTS"}
    return off, collections.Counter(v for k, o, sups, req in b["scopes"] for s in sups for v in s if v in off)


def _fix_officers(b, targets, hi):
    """Officers in hi become fixed (type OFFICER_FIXED) and leave every support."""
    hin = {b["edges"][v] for v in hi}
    strip = lambda s: tuple(v for v in s if v not in hi)
    nb = dict(b, etype=[("OFFICER_FIXED" if i in hi else t) for i, t in enumerate(b["etype"])],
              scopes=[(k, o, [strip(s) for s in sups], req) for k, o, sups, req in b["scopes"]],
              assocs=[(k, o, t, [strip(s) for s in sups]) for k, o, t, sups in b["assocs"]])
    ntg = []
    for t in targets:
        sups = []
        for names, types in t["sups"]:
            kp = [(n, ty) for n, ty in zip(names, types) if n not in hin]
            sups.append((tuple(n for n, _ in kp), tuple(ty for _, ty in kp)))
        ntg.append(dict(t, sups=sups))
    return nb, ntg


def officer_cap(b, tg, D):
    """Only officers with at most D current directorships may be deleted (D
    None: every officer), on the whole graph."""
    off, deg = _officer_degrees(b)
    return _fix_officers(b, tg, {v for v in off if D is not None and deg[v] > D})


def local_officer_cap(b, t, D):
    """The cap D applies only to the officers in the full cone of target t
    (cone with every officer deletable); D "inf": none. Returns the base and
    the single target."""
    off, deg = _officer_degrees(b)
    E = target_cone(loader.with_target(loader.from_dict(b, b.get("dataset", "")), t))[0]
    loc = {v for v in E if v in off}
    return _fix_officers(b, [t], set() if D == "inf" else {v for v in loc if deg[v] > int(D)})


def extended_icij(b, tg, facts):
    """The case-study policy (Q5) on ICIJ with officer deletion. Two more
    operations, each one deletable variable: OFFICER_LABEL "lab|o" (deleting
    it relabels officer o to Intermediary) and JUR_EXISTS "jur|a" (deleting
    company a's jurisdiction). K3 becomes "a company with a director keeps an
    Officer director" (each support also needs the director's label), and K6
    (EM, label scope) "every company keeps its jurisdiction". Witnesses need
    the labels of their officers and, for templates T2 and T3, the
    jurisdictions they test. Returns the policy with every operation (p2)
    and the one without relabeling an officer (p2d, for deletions only)."""
    rho = b["rho"]
    edges, etype, lab, jur = list(b["edges"]), list(b["etype"]), {}, {}

    def new(name, ty):
        edges.append(name)
        etype.append(ty)
        return len(edges) - 1
    off_of = {i: facts["dir"][e][0] for i, (e, t) in enumerate(zip(b["edges"], b["etype"])) if t in (rho, "CAND_" + rho)}
    for o in sorted(set(off_of.values())):
        lab[o] = new("lab|" + o, "OFFICER_LABEL")
    for a in sorted(facts["jur"]):
        if facts["jur"][a] is not None:
            jur[a] = new("jur|" + a, "JUR_EXISTS")
    k3 = [i for i, (n, m) in enumerate(b["keys"]) if n == "K3"][0]
    sc = {o: sups for k, o, sups, req in b["scopes"] if k == k3}
    assocs = [(k, o, t, [tuple(s) + (lab[off_of[s[0]]],) for s in sc[o]] if k == k3 else sups)
              for k, o, t, sups in b["assocs"]]
    k6 = len(b["keys"])
    assocs += [(k6, a, ("u", a, facts["jur"][a]), [(jur[a],)]) for a in sorted(jur)]
    ntg = []
    for t in tg:
        sups = []
        for names, types in t["sups"]:
            dirs = [n for n, ty in zip(names, types) if ty in (rho, "CAND_" + rho)]
            offs = sorted({facts["dir"][n][0] for n in dirs})
            add = ["lab|" + o for o in offs]
            if t["template"] in ("T2", "T3"):
                add += ["jur|" + a for a in sorted({facts["dir"][n][1] for n in dirs})]
            sups.append((tuple(names) + tuple(add),
                         tuple(types) + ("OFFICER_LABEL",) * len(offs) + ("JUR_EXISTS",) * (len(add) - len(offs))))
        ntg.append(dict(t, sups=sups))
    p2 = dict(b, edges=edges, etype=etype, keys=list(b["keys"]) + [("K6", "EM")],
              objects=list(b["objects"]) + [sorted(jur)], assocs=assocs,
              del_types=["OFFICER_EXISTS", "OFFICER_LABEL", "JUR_EXISTS"])
    p2d = dict(p2, del_types=["OFFICER_EXISTS", "JUR_EXISTS"])
    return p2, p2d, ntg


# ------------------------------------------------------------------- coverage
def coverage(b, ds, p):
    """The keys apply to a seeded random p% of the key objects (the first p%
    of one shuffled order, so the levels are nested); the other objects lose
    their key matches and scope conditions. The graph is unchanged."""
    objs = sorted({a[1] for a in b["assocs"]} | {s[1] for s in b["scopes"]}, key=str)
    random.Random(f"coverage-{ds}").shuffle(objs)
    cov = set(objs[:round(len(objs) * p / 100)])
    return dict(b, objects=[[o for o in lst if o in cov] for lst in b["objects"]],
                assocs=[a for a in b["assocs"] if a[1] in cov], scopes=[s for s in b["scopes"] if s[1] in cov])


# --------------------------------------------------------------- graph size
def nested_subset(b, t, ds, F):
    """1/F of the graph around target t: every key object of the target's
    cone, and every other key object o with h(o) < 1/F (h a seeded uniform
    value, so the subsets are nested), with the edges their key matches and
    scope conditions use; edges in no key match follow the same rule on their
    own h value, and the target's witness edges are always kept. The cone is
    closed under key rows, so it is the same in every subset."""
    h = lambda x: int(hashlib.md5(f"size-{ds}-{x}".encode()).hexdigest()[:12], 16) / 16**12
    objs = {a[1] for a in b["assocs"]} | {s[1] for s in b["scopes"]}
    attached = {v for a in b["assocs"] for s in a[3] for v in s} | {v for c in b["scopes"] for s in c[2] for v in s}
    hv = {v: h(b["edges"][v]) for v in range(len(b["edges"])) if v not in attached}
    eid = {x: i for i, x in enumerate(b["edges"])}
    _, A, S, _ = target_cone(loader.with_target(loader.from_dict(b, ds), t))
    cone_objs = {b["assocs"][i][1] for i in A} | {b["scopes"][i][1] for i in S}
    wit = {eid[x] for n, _ in t["sups"] for x in n if x in eid}
    keep_o = {o for o in objs if o in cone_objs or h(o) < 1 / F}
    assocs = [a for a in b["assocs"] if a[1] in keep_o]
    scopes = [c for c in b["scopes"] if c[1] in keep_o]
    keep = set(wit) | {v for v, x in hv.items() if x < 1 / F}
    keep |= {v for a in assocs for s in a[3] for v in s} | {v for c in scopes for s in c[2] for v in s}
    keep = sorted(keep)
    new = {v: i for i, v in enumerate(keep)}
    m = lambda sups: [tuple(new[v] for v in s) for s in sups]
    return dict(b, edges=[b["edges"][v] for v in keep], etype=[b["etype"][v] for v in keep],
                objects=[[o for o in lst if o in keep_o] for lst in b["objects"]],
                assocs=[(a[0], a[1], a[2], m(a[3])) for a in assocs],
                scopes=[(c[0], c[1], m(c[2]), c[3]) for c in scopes])


# ------------------------------------------------------------------ structure
def structure(B, t):
    """Editable edges of the graph, of the target's current witnesses
    (target), and of its cone (cone_editable); cone counts every cone edge.
    B is a loaded base (respg.loader.load_base)."""
    rho = B.rho
    cur = {x for n, ty in t["sups"] if not any(y.startswith("CAND_") for y in ty) for x, y in zip(n, ty) if y == rho}
    inst = loader.with_target(B, t)
    E = target_cone(inst)[0]
    return dict(tpl=t["template"], graph=sum(1 for d in B.dom if len(d) > 1), target=len(cur), cone=len(E),
                cone_editable=sum(1 for e in E if len(inst.dom[e]) > 1))


def jobs(lines, path):
    """Write a job file: dataset, target, method, limit (tab-separated)."""
    with open(path, "w") as f:
        f.writelines(f"{d}\t{t}\t{m}\t{lim}\n" for d, t, m, lim in lines)
    print(path, len(lines), "jobs")

