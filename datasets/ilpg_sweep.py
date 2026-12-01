"""ILPG settings: the article-number rule ("inside one law, no two articles
have the same number") holds only for the laws of the k most recent
legislatures; step s covers k = STEPS[s] of them, the last step every law.

Every article keeps its identifier key (it belongs to exactly one law):
only its descriptor changes. For a covered law it stays (number, law); for
an uncovered law it becomes (the article's own id, law), which never
collides. Graph, alternatives, and targets (T1-T3 of ilpg_art, then T4-T5
of ilpg_art_y) are the same at every step.

Writes base_ilpg_sw<s>.pkl and targets_ilpg_sw<s>.pkl (s = 0..6) into DATA.
Section 5 uses ilpg_sw2 (two legislatures; Q2, Q3), ilpg_sw0..sw5 (the
ILPG panel of Figure 7), and ilpg_sw6 (every law; Q1).
Usage: python -m datasets.ilpg_sweep DATA"""
import json
import pickle
import sys

from .db import driver, run

STEPS = [0, 1, 2, 4, 7, 12, None]          # None: every law, with or without a legislature

data = sys.argv[1]
base = pickle.load(open(f"{data}/base_ilpg_art.pkl", "rb"))
assert base["keys"][0][0] == "K1"
tg = pickle.load(open(f"{data}/targets_ilpg_art.pkl", "rb")) + pickle.load(open(f"{data}/targets_ilpg_art_y.pkl", "rb"))

d = driver("ilpg")
legs = [r["s"] for r in run(d, "MATCH (h:Legislature) RETURN h.startDate AS s ORDER BY s DESC")]
law_start = {r["l"]: r["s"] for r in run(d, """MATCH (l:Law) OPTIONAL MATCH (l)-[:UNDER_LEGISLATURE]->(h)
                                               RETURN elementId(l) AS l, h.startDate AS s""")}
d.close()

for s, k in enumerate(STEPS):
    cut = set(legs[:k]) if k is not None else None
    covered = (lambda c: True) if k is None else (lambda c, cut=cut: law_start.get(c) in cut)
    assocs = []
    for a in base["assocs"]:
        if a[0] == 0 and not covered(a[2][1]):
            _, o, (p, c), sup = a
            a = (0, o, (json.dumps("#" + o), c), sup)
        assocs.append(a)
    pickle.dump(dict(base, assocs=assocs, dataset=f"ilpg_sw{s}"), open(f"{data}/base_ilpg_sw{s}.pkl", "wb"), protocol=5)
    pickle.dump(tg, open(f"{data}/targets_ilpg_sw{s}.pkl", "wb"), protocol=5)
    print(f"ilpg_sw{s}: rule on", k if k is not None else "all", "legislatures,",
          sum(1 for c in law_start if covered(c)), "laws", flush=True)
