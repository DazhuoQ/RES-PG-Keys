"""Compiled instances from the pickles written by datasets/compile.py:
base_<ds>.pkl (graph, keys, scopes) and targets_<ds>.pkl (target witnesses)."""
import pickle

from .instance import Instance, Key, Assoc, ScopeCond


def load_base(ds, path="."):
    with open(f"{path}/base_{ds}.pkl", "rb") as f:
        return from_dict(pickle.load(f), ds)


def from_dict(b, ds):
    """The compiled instance of a base dict, without target witnesses."""
    rho = b["rho"]
    # other variable types that may be deleted: the Existence edges of
    # containers or officers (vertex deletion, Section 3.1)
    deletable = set(b.get("del_types", ()))
    z0, dom = [], []
    for t in b["etype"]:
        if t == rho or t in deletable:
            z0.append(1); dom.append((0, 1))
        elif t == "CAND_" + rho:
            z0.append(0); dom.append((0, 1))
        else:
            z0.append(1); dom.append((1,))
    inst = Instance(z0, dom, [], [Key(n, m) for n, m in b["keys"]], b["objects"],
                    [Assoc(k, o, t, s) for k, o, t, s in b["assocs"]],
                    [ScopeCond(k, o, s, r) for k, o, s, r in b["scopes"]],
                    edge_info=b["etype"], name=ds)
    inst.build_indexes()
    inst.eid = {x: i for i, x in enumerate(b["edges"])}
    inst.rho = rho
    return inst


def load_targets(ds, path="."):
    with open(f"{path}/targets_{ds}.pkl", "rb") as f:
        return pickle.load(f)


def with_target(base, target):
    """A shallow copy of base with the target's witnesses; edges that only
    occur in witnesses are appended with a fixed status."""
    rho = base.rho
    z0, dom, info = list(base.z0), list(base.dom), list(base.edge_info)
    eid = dict(base.eid)
    extra = 0
    wits = set()
    for sup, ty in target["sups"]:
        ids = []
        for x, t in zip(sup, ty):
            if x not in eid:
                eid[x] = len(z0); extra += 1
                if t == rho:
                    z0.append(1); dom.append((0, 1))
                elif t == "CAND_" + rho:
                    z0.append(0); dom.append((0, 1))
                else:
                    z0.append(1); dom.append((1,))
                info.append(t)
            ids.append(eid[x])
        wits.add(tuple(sorted(set(ids))))
    inst = Instance(z0, dom, sorted(wits), base.keys, base.objects, base.assocs, base.scopes,
                    edge_info=info, name=f"{base.name}:{target['template']}:{target['binding']}")
    n = len(z0)
    inst.edge_assocs = base.edge_assocs + [[] for _ in range(extra)]
    inst.edge_scopes = base.edge_scopes + [[] for _ in range(extra)]
    inst.obj_row, inst.tup_row = base.obj_row, base.tup_row
    inst._base = base
    inst.edge_witnesses = [[] for _ in range(n)]
    for w, s in enumerate(inst.witnesses):
        for e in s:
            inst.edge_witnesses[e].append(w)
    return inst
