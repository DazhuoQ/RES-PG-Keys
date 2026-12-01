"""Independent feasibility check of a status vector (Definition 2).

It re-evaluates the target, scope, and key semantics from the compiled
supports with plain set semantics, without using any constraint
formulation of the methods.
"""
from collections import defaultdict
from .instance import cond_value, support_true


def check(inst, z):
    """Return (ok, cost, reasons)."""
    reasons = []
    for e, v in enumerate(z):
        if v not in inst.dom[e]:
            reasons.append(f"edge {e} status {v} not permitted")
            break
    alive = [w for w, s in enumerate(inst.witnesses) if support_true(s, z)]
    if alive:
        reasons.append(f"{len(alive)} target witnesses survive")
    for c in inst.scopes:
        if cond_value(c.supports, z) != c.required:
            reasons.append(f"scope of key {inst.keys[c.key].name} changed for {c.obj}")
            break
    # descriptors per (key, object) and owners per (key, tuple)
    desc = defaultdict(set)
    owners = defaultdict(set)
    for a in inst.assocs:
        if cond_value(a.supports, z):
            desc[(a.key, a.obj)].add(a.tup)
            owners[(a.key, a.tup)].add(a.obj)
    for k, key in enumerate(inst.keys):
        for o in inst.objects[k]:
            n = len(desc[(k, o)])
            if key.mandatory and n < 1:
                reasons.append(f"M of {key.name} violated for {o}")
                break
            if key.singleton and n > 1:
                reasons.append(f"S of {key.name} violated for {o}")
                break
    for (k, v), os_ in owners.items():
        if len(os_) > 1:
            reasons.append(f"E of {inst.keys[k].name} violated on {v}")
            break
    cost = sum(1 for e, v in enumerate(z) if v != inst.z0[e])
    return (not reasons), cost, reasons
