"""Small compiled instances for the tests: the paper's running example and
random instances (workers employed at companies, alternatives, cohorts,
managers, companies located in hubs, anchored scopes, mentors)."""
import random

from respg import validate
from respg.instance import Assoc, Instance, Key, ScopeCond

WORKERS = {  # name: (employeeNo, labels)
    "alice": (17, {"Mentor"}), "bob": (17, {"Manager"}), "eve": (23, set()),
    "grace": (31, set()), "dana": (42, {"Manager"}), "cara": (23, {"Mentor"}),
    "dan": (23, set()), "fran": (31, set())}
CITY = {"A": "Paris", "B": "Lyon", "C": "Nice", "D": "Lyon"}
EDGES = [  # id, type, src, dst
    ("e1", "WorksAt", "alice", "A"), ("e2", "Reserve", "alice", "B"),
    ("e3", "WorksAt", "bob", "B"), ("e4", "Reserve", "bob", "C"),
    ("f1", "WorksAt", "cara", "A"), ("f2", "Reserve", "cara", "B"),
    ("f3", "WorksAt", "dan", "B"), ("f4", "Reserve", "dan", "C"),
    ("f5", "WorksAt", "eve", "C"), ("f6", "Reserve", "eve", "D"),
    ("g1", "WorksAt", "fran", "A"), ("g2", "Reserve", "fran", "B"),
    ("g3", "WorksAt", "grace", "B"), ("g4", "Reserve", "grace", "C"),
    ("d", "WorksAt", "dana", "C"),
    ("m1", "Mentors", "alice", "cara"), ("m2", "Mentors", "cara", "fran"),
    ("o1", "Owns", "A", "atlas"), ("o2", "Owns", "D", "boreal"),
    ("l1", "LocatedIn", "A", "Paris"), ("l2", "LocatedIn", "B", "Lyon"),
    ("l3", "LocatedIn", "C", "Nice"), ("l4", "LocatedIn", "D", "Lyon"),
]


def running_example(keys=("emp", "men")):
    """The running example (Figure 2, Example 4): workers, their employments
    (WorksAt, deletable), reserves (relabeled to WorksAt), and Mentors edges
    (deletable); the target pairs a mentor and a mentee at the restricted
    company A. Further keys: prj, mgr, city, act (Appendix A)."""
    ids = {name: i for i, (name, *_) in enumerate(EDGES)}
    z0, dom = [], []
    for name, t, s, d in EDGES:
        if t == "WorksAt":
            z0.append(1); dom.append((0, 1))
        elif t == "Reserve":
            z0.append(0); dom.append((0, 1))     # 1 = relabeled to WorksAt
        elif t == "Mentors":
            z0.append(1); dom.append((0, 1))
        else:
            z0.append(1); dom.append((1,))
    emp = [(i, s, d) for i, (n, t, s, d) in enumerate(EDGES) if t in ("WorksAt", "Reserve")]
    K, objects, assocs, scopes = [], [], [], []

    def key(name, mode, objs):
        K.append(Key(name, mode)); objects.append(list(objs)); return len(K) - 1
    if "emp" in keys:
        k = key("emp", "ID", WORKERS)
        for i, w, c in emp:
            assocs.append(Assoc(k, w, (WORKERS[w][0], c), [(i,)]))
    if "men" in keys:
        k = key("men", "ID", [w for w, (_, l) in WORKERS.items() if "Mentor" in l])
        for i, (n, t, s, d) in enumerate(EDGES):
            if t == "Mentors":
                assocs.append(Assoc(k, s, d, [(i,)]))
    if "prj" in keys:
        k = key("prj", "ID", ["atlas", "boreal"])
        for i, (n, t, s, d) in enumerate(EDGES):
            if t == "Owns":
                assocs.append(Assoc(k, d, s, [(i,)]))
    if "mgr" in keys:
        k = key("mgr", "E", [w for w, (_, l) in WORKERS.items() if "Manager" in l])
        for i, w, c in emp:
            if "Manager" in WORKERS[w][1]:
                assocs.append(Assoc(k, w, c, [(i,)]))
    if "city" in keys:
        k = key("city", "E", WORKERS)
        loc = {s: i for i, (n, t, s, d) in enumerate(EDGES) if t == "LocatedIn"}
        for i, w, c in emp:
            assocs.append(Assoc(k, w, (WORKERS[w][0], CITY[c]), [(i, loc[c])]))
    if "act" in keys:   # anchored scope: workers with a WorksAt edge
        k = key("act", "EM", WORKERS)
        for w in WORKERS:
            sups = [(i,) for i, ww, c in emp if ww == w]
            req = any(z0[i] for (i,) in sups)
            scopes.append(ScopeCond(k, w, sups, req))
            assocs.append(Assoc(k, w, ("badge", w), [()]))
    # target: mentor and mentee both work at the restricted company A
    wit = []
    for i, (n, t, m, n2) in enumerate(EDGES):
        if t != "Mentors":
            continue
        for j, w1, c1 in emp:
            for k2, w2, c2 in emp:
                if w1 == m and w2 == n2 and c1 == c2 == "A":
                    wit.append(tuple(sorted({i, j, k2})))
    inst = Instance(z0, dom, sorted(set(wit)), K, objects, assocs, scopes,
                    edge_info=[n for n, *_ in EDGES], name="running:" + "+".join(keys))
    return inst.build_indexes()


def random_instance(seed, W=8, C=3, M=4, H=2, reserves=1, p_mgr=0.3, keys=("emp",),
             modes=None, hub_editable=False, target="pair", n_targets=2, mentors=0):
    rnd = random.Random(seed)
    modes = modes or {}
    for attempt in range(1000):
        cohort = [rnd.randrange(C) for _ in range(W)]
        # initial employment with distinct (cohort, company)
        used = set(); emp = []
        ok = True
        for w in range(W):
            choices = [c for c in range(M) if (cohort[w], c) not in used]
            if not choices:
                ok = False; break
            c = rnd.choice(choices); used.add((cohort[w], c)); emp.append(c)
        if ok:
            break
    assert ok, "no valid initial employment"
    city = [rnd.randrange(H) for _ in range(M)]
    if "city" in keys:
        # make the city key valid initially: drop collisions by re-cohorting
        seen = set()
        for w in range(W):
            while (cohort[w], city[emp[w]]) in seen:
                cohort[w] += C
            seen.add((cohort[w], city[emp[w]]))
    z0, dom, info = [], [], []

    def edge(z, d, name):
        z0.append(z); dom.append(d); info.append(name); return len(z0) - 1
    works = {}   # (w, c) -> edge
    for w in range(W):
        works[(w, emp[w])] = edge(1, (0, 1), f"W{w}-C{emp[w]}")
        others = [c for c in range(M) if c != emp[w]]
        for c in rnd.sample(others, min(reserves, len(others))):
            works[(w, c)] = edge(0, (0, 1), f"R{w}-C{c}")
    loc = {}
    for c in range(M):
        loc[c] = edge(1, (0, 1) if hub_editable else (1,), f"L{c}-H{city[c]}")
    men = {}
    for _ in range(mentors):
        a, b = rnd.sample(range(W), 2)
        if (a, b) not in men:
            men[(a, b)] = edge(1, (0, 1), f"M{a}-{b}")
    mgr = [w for w in range(W) if rnd.random() < p_mgr]
    K, objects, assocs, scopes = [], [], [], []

    def key(name, mode, objs):
        K.append(Key(name, mode)); objects.append(list(objs)); return len(K) - 1
    if "emp" in keys:
        k = key("emp", modes.get("emp", "ID"), range(W))
        for (w, c), e in works.items():
            assocs.append(Assoc(k, w, (cohort[w], c), [(e,)]))
    if "mgr" in keys:
        k = key("mgr", modes.get("mgr", "E"), mgr)
        for (w, c), e in works.items():
            if w in mgr:
                assocs.append(Assoc(k, w, c, [(e,)]))
    if "city" in keys:
        k = key("city", modes.get("city", "E"), range(W))
        for (w, c), e in works.items():
            assocs.append(Assoc(k, w, (cohort[w], city[c]), [(e, loc[c])]))
    if "act" in keys:
        k = key("act", "EM", range(W))
        for w in range(W):
            sups = [(e,) for (ww, c), e in works.items() if ww == w]
            scopes.append(ScopeCond(k, w, sups, any(z0[s[0]] for s in sups)))
            assocs.append(Assoc(k, w, ("badge", w), [()]))
    if "men" in keys and men:
        mentors_ = sorted(set(a for a, b in men))
        k = key("men", modes.get("men", "ES"), mentors_)
        for (a, b), e in men.items():
            assocs.append(Assoc(k, a, b, [(e,)]))
    wit = set()
    tgt_comp = rnd.sample(range(M), min(n_targets, M))
    for c in tgt_comp:
        ws = [w for w in range(W) if (w, c) in works]
        if target == "single":
            for w in ws:
                wit.add((works[(w, c)],))
        elif target == "pair":
            for i in range(len(ws)):
                for j in range(i + 1, len(ws)):
                    wit.add(tuple(sorted((works[(ws[i], c)], works[(ws[j], c)]))))
        elif target == "path":       # worker at c located in its hub
            for w in ws:
                wit.add(tuple(sorted((works[(w, c)], loc[c]))))
        elif target == "mentor":
            for (a, b), e in men.items():
                if (a, c) in works and (b, c) in works:
                    wit.add(tuple(sorted({e, works[(a, c)], works[(b, c)]})))
    inst = Instance(z0, dom, sorted(wit), K, objects, assocs, scopes, edge_info=info,
                    name=f"rand{seed}").build_indexes()
    ok, _, why = validate.check(inst, z0)
    # the initial graph must satisfy the keys (witnesses may exist)
    why = [r for r in why if "witnesses" not in r]
    assert not why, why
    return inst
