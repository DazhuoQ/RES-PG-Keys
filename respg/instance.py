"""Compiled instances of resilience under PG-Keys (Section 4.1).

An instance is the materialization of the target, scope, and descriptor
queries on the prospective graph G+ (every edge that some intervention can
make present). Every method reads only this structure, so all methods see
exactly the same input.

Edges are integers 0..n-1. A support is a tuple of edge ids.
"""
from dataclasses import dataclass, field
from collections import defaultdict

MODES = {"E": (False, False), "EM": (True, False), "ES": (False, True), "ID": (True, True)}  # (M, S)


@dataclass
class Key:
    name: str
    mode: str                      # E, EM, ES, ID

    @property
    def mandatory(self):
        return MODES[self.mode][0]

    @property
    def singleton(self):
        return MODES[self.mode][1]


@dataclass
class Assoc:                       # association a = (key, obj, tup)
    key: int
    obj: object
    tup: object
    supports: list                 # list of tuples of edge ids (empty tuple = always true)


@dataclass
class ScopeCond:                   # scope condition of (key, obj)
    key: int
    obj: object
    supports: list
    required: bool                 # True: o in S0 must stay; False: o must not enter


@dataclass
class Instance:
    z0: list                       # initial status per edge (0/1)
    dom: list                      # permitted statuses per edge, tuple subset of (0, 1)
    witnesses: list                # supports W_w of target witnesses in G+
    keys: list                     # Key
    objects: list                  # objects[k] = list of objects in S0 of key k
    assocs: list                   # Assoc (objects in S0 only)
    scopes: list                   # ScopeCond
    edge_info: list = field(default_factory=list)   # optional metadata per edge
    name: str = ""

    # ---- indexes (materialization; built once, shared by all methods) ----
    def build_indexes(self):
        n = len(self.z0)
        # one association per (key, object, tuple), with the union of supports
        merged, order = {}, []
        for a in self.assocs:
            k = (a.key, a.obj, a.tup)
            if k in merged:
                merged[k].supports = sorted(set(merged[k].supports) | set(map(tuple, a.supports)))
            else:
                merged[k] = Assoc(a.key, a.obj, a.tup, sorted(set(map(tuple, a.supports))))
                order.append(k)
        self.assocs = [merged[k] for k in order]
        self.edge_assocs = [[] for _ in range(n)]
        self.edge_scopes = [[] for _ in range(n)]
        self.edge_witnesses = [[] for _ in range(n)]
        self.obj_row = defaultdict(list)       # (k, o) -> assoc ids
        self.tup_row = defaultdict(list)       # (k, v) -> assoc ids
        for i, a in enumerate(self.assocs):
            self.obj_row[(a.key, a.obj)].append(i)
            self.tup_row[(a.key, a.tup)].append(i)
            for s in a.supports:
                for e in s:
                    self.edge_assocs[e].append(i)
        for i, c in enumerate(self.scopes):
            for s in c.supports:
                for e in s:
                    self.edge_scopes[e].append(i)
        for w, s in enumerate(self.witnesses):
            for e in s:
                self.edge_witnesses[e].append(w)
        for e in range(n):
            self.edge_assocs[e] = sorted(set(self.edge_assocs[e]))
            self.edge_scopes[e] = sorted(set(self.edge_scopes[e]))
            self.edge_witnesses[e] = sorted(set(self.edge_witnesses[e]))
        for k in range(len(self.keys)):
            for o in self.objects[k]:
                self.obj_row.setdefault((k, o), [])
        return self

    @property
    def n_edges(self):
        return len(self.z0)

    def row_bounds(self, k, o):
        key = self.keys[k]
        n = len(self.obj_row[(k, o)])
        lo = 1 if key.mandatory else 0
        hi = 1 if key.singleton else n
        return lo, hi


def support_true(sup, z):
    return all(z[e] for e in sup)


def cond_value(supports, z):
    return any(support_true(s, z) for s in supports)
