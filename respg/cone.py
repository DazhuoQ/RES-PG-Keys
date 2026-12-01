"""Target cone (Lemma 4.1): the edges, key associations, and scope
conditions that an optimal intervention may need to change.

It is the closure of the witnesses that can be present: those present now,
and those whose absent edges all enter the cone as free edges. A free
(editable) edge brings in every association and scope condition whose
supports use it, and an association brings in the other associations of
its rows (the same object, or the same descriptor). Fixed edges are
recorded but not expanded.
"""
from collections import defaultdict


def target_cone(inst):
    """Return (edges, assocs, scopes, blocked): the sets of edge,
    association, and scope-condition ids of the cone, and the recorded
    alternatives that can never be activated (they would complete a
    witness whose other edges are fixed and present)."""
    I = inst
    blocked = set()
    for s in I.witnesses:
        cand, ok = set(), True
        for e in s:
            if I.z0[e]:
                ok = ok and tuple(I.dom[e]) == (1,)
            elif len(I.dom[e]) > 1:
                cand.add(e)
            elif 1 not in I.dom[e]:
                ok = False
        if ok and len(cand) == 1:
            blocked |= cand
    free = lambda f: len(I.dom[f]) > 1 and f not in blocked

    # witnesses enter the cone once all their absent free edges have
    need, waiting, seeds = {}, defaultdict(list), []
    for w, s in enumerate(I.witnesses):
        es, never = set(), False
        for e in s:
            if I.z0[e]:
                continue
            if 1 not in I.dom[e] or e in blocked:
                never = True
                break
            if free(e):
                es.add(e)
        if never:
            continue
        need[w] = len(es)
        for e in es:
            waiting[e].append(w)
        if not es:
            seeds.append(w)

    seen_e, seen_a, seen_s, rows_seen = set(), set(), set(), set()
    estack, astack, wstack = [], [], list(seeds)
    done_w = set(seeds)

    def add_edge(f):
        if f in seen_e:
            return
        seen_e.add(f)
        if not free(f):
            return
        estack.append(f)
        if not I.z0[f]:
            for w in waiting.pop(f, ()):
                need[w] -= 1
                if need[w] == 0 and w not in done_w:
                    done_w.add(w)
                    wstack.append(w)

    def add_assoc(j):
        if j not in seen_a:
            seen_a.add(j)
            astack.append(j)
            for s in I.assocs[j].supports:
                for f in s:
                    add_edge(f)

    while estack or astack or wstack:
        while wstack:
            for e in I.witnesses[wstack.pop()]:
                add_edge(e)
        while estack:
            e = estack.pop()
            for i in I.edge_assocs[e]:
                add_assoc(i)
            for i in I.edge_scopes[e]:
                if i not in seen_s:
                    seen_s.add(i)
                    for s in I.scopes[i].supports:
                        for f in s:
                            add_edge(f)
        while astack:
            a = I.assocs[astack.pop()]
            for row in (("o", a.key, a.obj), ("t", a.key, a.tup)):
                if row not in rows_seen:
                    rows_seen.add(row)
                    ids = I.obj_row[(a.key, a.obj)] if row[0] == "o" else I.tup_row[(a.key, a.tup)]
                    for j in ids:
                        add_assoc(j)
    return seen_e, seen_a, seen_s, blocked
